"""Snowflake structured-output contract shared by access tests and analysis.

https://docs.snowflake.com/en/sql-reference/functions/ai_complete-structured-outputs
With show_details, structured output lives in structured_output[0].raw_message.
"""
import json,re


def object_schema(properties):
    return {'type': 'object', 'properties': properties,
            'required': list(properties), 'additionalProperties': False}


def records(*fields):
    return {'type': 'array', 'items': object_schema({key: {'type': 'string'} for key in fields})}


ANALYSIS_SCHEMA = object_schema({
    'summary': {'type': 'string'},
    'status': {'type': 'string', 'enum': ['healthy', 'attention', 'critical']},
    'findings': records('account','area','type','severity','object','finding','action','evidence'),
    'recommendations': {'type': 'array', 'items': object_schema({
        **{key:{'type':'string'} for key in ('account','area','priority','kind','object','action','reason','expected_impact','owner','validation')},
        'needs_approval': {'type': 'boolean'}})},
    'predictions': records('account','area','object','metric','forecast','basis','trend','likelihood','horizon','prevention'),
    'sections': records('account','area','title','status','assessment','score','score_basis'),
    'kpi_insights': records('account','area','metric','value','interpretation','action','evidence'),
    'account_assessments': records('account','label','status','assessment','priority_action'),
    'evidence_gaps': records('account','area','source','limitation','impact','action'),
    'answer': {'type': 'string'},
})


def _literal(value):
    # Only the static schema is rendered as SQL; model and prompt remain bound.
    if isinstance(value, dict):
        return '{' + ','.join(_literal(k) + ':' + _literal(v) for k, v in value.items()) + '}'
    if isinstance(value, list):
        return '[' + ','.join(_literal(v) for v in value) + ']'
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return json.dumps(value)


def analysis_sql(max_tokens=4096,error_details=True):
    if max_tokens not in (512, 4096, 8192):
        raise ValueError('Unsupported completion budget')
    response_format = _literal({'type': 'json', 'schema': ANALYSIS_SCHEMA})
    return ("SELECT AI_COMPLETE(model => %s, prompt => %s, "
            "model_parameters => {'temperature':0, 'max_tokens':" + str(max_tokens) + "}, "
            'response_format => ' + response_format + ', show_details => TRUE'+(', return_error_details => TRUE' if error_details else '')+') AS response')


class AnalysisResponseError(ValueError):
    def __init__(self, kind, message=None):
        self.kind = kind
        super().__init__(message or kind)


def decode_envelope(raw):
    if raw is None:raise AnalysisResponseError('empty_response')
    try:
        envelope = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(envelope,str):envelope=json.loads(envelope)
    except (ValueError, TypeError):
        raise AnalysisResponseError('invalid_response') from None
    if envelope is None:raise AnalysisResponseError('empty_response')
    if not isinstance(envelope, dict):
        raise AnalysisResponseError('invalid_response')
    if 'value' in envelope and 'error' in envelope:
        if envelope['error']:
            # Categorize provider messages without returning prompt text or raw errors.
            raise AnalysisResponseError(error_kind(RuntimeError(str(envelope['error']))))
        return decode_envelope(envelope['value'])
    return envelope


def parse_analysis(envelope, max_tokens):
    usage = envelope.get('usage') or {}
    structured = envelope.get('structured_output')
    choices = envelope.get('choices')
    finish_reason = envelope.get('finish_reason')
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        finish_reason = choices[0].get('finish_reason', finish_reason)
    if finish_reason in ('length', 'max_tokens'):
        raise AnalysisResponseError('output_truncated')
    try:
        if isinstance(structured, list) and structured:
            result = structured[0]['raw_message']
        elif isinstance(structured, dict):
            result = structured.get('raw_message', structured)
        else:
            # Retain compatibility with the documented unstructured envelope.
            result = choices[0]['messages']
        if isinstance(result, str):
            text = result.strip()
            if text.startswith('```'):
                text = text.split('\n', 1)[1].rsplit('```', 1)[0]
            result = json.loads(text)
    except (ValueError, TypeError, KeyError, IndexError):
        kind = 'output_truncated' if usage.get('completion_tokens', 0) >= max_tokens else 'invalid_json'
        raise AnalysisResponseError(kind) from None
    if not isinstance(result, dict) or not isinstance(result.get('summary'), str) or not result['summary'].strip():
        raise AnalysisResponseError('invalid_analysis_schema')
    for field in ('findings', 'recommendations', 'predictions','sections','kpi_insights','account_assessments','evidence_gaps'):
        if field in result and (not isinstance(result[field], list) or any(not isinstance(item, dict) for item in result[field])):
            raise AnalysisResponseError('invalid_analysis_schema')
        if field in ('findings','recommendations','predictions'):result.setdefault(field, [])
    if 'answer' in result and not isinstance(result['answer'], str):
        raise AnalysisResponseError('invalid_analysis_schema')
    if 'status' in result and result['status'] not in ('healthy', 'attention', 'critical'):
        raise AnalysisResponseError('invalid_analysis_schema')
    return result


def error_kind(exc):
    if isinstance(exc, AnalysisResponseError):
        return exc.kind
    text = str(exc).lower()
    if 'return_error_details' in text and any(word in text for word in ('invalid argument','invalid named','unknown argument','unexpected','too many arguments')):
        return 'error_details_unavailable'
    if getattr(exc,'errno',None)==390915 or '390915' in text or 'marked for decommission' in text:
        return 'account_decommissioned'
    if '10013' in text or 'forbidden by its access permissions' in text:return 'network_blocked'
    if any(word in text for word in ('failed to login','jwt token','incorrect username or password')):return 'authentication_failed'
    if any(word in text for word in ('context window','context length','too many tokens','max sequence length','maximum context','input length exceeds')):return 'context_limit'
    if any(word in text for word in ('maximum output tokens','max output tokens','output token limit','max_tokens exceeded','generation exceeded','maximum response tokens','response too large','output length exceeded','unexpected end of json','unterminated string')):return 'output_truncated'
    if any(word in text for word in ('content filter','guardrail','content blocked')):return 'content_filtered'
    if 'privilege' in text or 'not authorized' in text or 'permission' in text:
        return 'permission_denied'
    if 'timeout' in text or 'timed out' in text:
        return 'timeout'
    if 'rate limit' in text or 'too many requests' in text:
        return 'rate_limited'
    if 'model' in text and any(word in text for word in ('unsupported', 'not available', 'unknown', 'not found')):
        return 'model_unavailable'
    return 'provider_error'

TRANSIENT_ERRORS={'empty_response','invalid_response','timeout','rate_limited'}

def guidance(kind):
    return {
        'account_decommissioned':'Snowflake has marked this account for decommission (390915). Contact your Snowflake organization administrator or Snowflake support to resolve the account status, or select another active LLM account at the top of ASTRO. AI_COMPLETE cannot run until the selected account accepts login.',
        'permission_denied':'Check the active session role for USE AI FUNCTIONS (or USE AI FUNCTION AI_COMPLETE), plus SNOWFLAKE.CORTEX_USER or SNOWFLAKE.AI_FUNCTIONS_USER. Also verify access to the selected model.',
        'authentication_failed':'Verify the selected account credentials and key/token configuration.',
        'network_blocked':'The local machine blocked the Snowflake connection; check its network/proxy permissions.',
        'model_unavailable':'Check model RBAC/allowlist and regional availability in this account. Use an approved available model.',
        'empty_response':'Snowflake returned NULL without a completion. ASTRO retries, increases the output budget and subdivides eligible evidence groups. Review provider diagnostics and query IDs if bounded recovery cannot finish; a small access test does not validate every analysis input.',
        'invalid_response':'Snowflake returned an invalid inference envelope. Retry the same model and inspect Snowflake query history if it persists.',
        'timeout':'The inference request timed out. ASTRO allows 180 seconds of network wait and a 300-second statement limit for AI calls.',
        'rate_limited':'The model is rate-limited; retry after capacity is available.',
        'content_filtered':'Snowflake filtered the request or response. Review the affected evidence and query ID with your administrator; ASTRO does not bypass content filters.',
        'context_limit':'The evidence exceeds this model context limit; select a model with a larger context window.',
        'output_truncated':'The model returned incomplete JSON or exhausted output capacity. ASTRO uses bounded outputs and smaller evidence/synthesis requests; successful checkpoints remain saved. Refresh resumes completed work.',
    }.get(kind,'Check the Snowflake query history for this request; prior saved analyses remain available.')

def diagnostic_suffix(exc,connection=None):
    details=[]
    code=getattr(exc,'errno',None)
    if isinstance(code,int):details.append(f'code {code}')
    state=str(getattr(exc,'sqlstate','') or '')
    if re.fullmatch(r'[A-Z0-9]{5}',state):details.append('SQLSTATE '+state)
    query=str(getattr(exc,'sfqid',None) or getattr(connection,'_astro_last_query_id',None) or '')
    if re.fullmatch(r'[A-Za-z0-9-]{20,80}',query):details.append('query '+query)
    return ' ['+', '.join(details)+']' if details else ''


def model_choices(account, tier):
    explicit = account['settings'].get('model')
    return [explicit] if explicit else {
        'efficient': ['claude-haiku-4-5', 'llama3.1-8b'],
        'balanced': ['llama3.1-70b', 'claude-haiku-4-5'],
        'intelligent': ['claude-sonnet-4-5', 'llama3.1-70b'],
    }[tier]
