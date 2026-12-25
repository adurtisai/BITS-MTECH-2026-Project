"""Response contracts and real-world truncated completion regression checks."""
from contextlib import contextmanager
import json
import pytest
from llm_usage_metrics.cortex_response import (
    AnalysisResponseError, analysis_sql, decode_envelope, parse_analysis,
)
from llm_usage_metrics import complete_analysis as complete, workflow


def result():
    return {'summary': 'Analysis completed', 'status': 'attention', 'findings': [],
            'recommendations': [], 'predictions': [], 'answer': 'Review evidence.'}


@pytest.mark.parametrize('encoded', [False, True])
@pytest.mark.parametrize('shape', ['structured_list', 'structured_object', 'legacy'])
def test_snowflake_response_shapes(shape, encoded):
    value = result()
    if shape == 'structured_list':
        envelope = {'structured_output': [{'raw_message': value}]}
    elif shape == 'structured_object':
        envelope = {'structured_output': {'raw_message': json.dumps(value)}}
    else:
        envelope = {'choices': [{'messages': '```json\n' + json.dumps(value) + '\n```'}]}
    envelope['usage'] = {'prompt_tokens': 10, 'completion_tokens': 20}
    raw = json.dumps(envelope) if encoded else envelope
    assert parse_analysis(decode_envelope(raw), 4096) == value


@pytest.mark.parametrize('raw', [None, 'not JSON', '[]', 7])
def test_invalid_envelope_is_rejected(raw):
    with pytest.raises(AnalysisResponseError):
        decode_envelope(raw)


def test_truncated_output_identified_from_usage():
    envelope = {'choices': [{'messages': '{"summary":"cut off'}],
                'usage': {'completion_tokens': 4096}}
    with pytest.raises(AnalysisResponseError, match='output_truncated'):
        parse_analysis(envelope, 4096)


def test_explicit_finish_reason_cannot_be_saved_as_success():
    envelope = {'choices': [{'messages': json.dumps(result()), 'finish_reason': 'length'}]}
    with pytest.raises(AnalysisResponseError, match='output_truncated'):
        parse_analysis(envelope, 4096)


@pytest.mark.parametrize('patch', [{'findings': ['bad']}, {'answer': 123}, {'status': 'unknown'}, {'summary': ''}])
def test_invalid_analysis_shape_is_rejected(patch):
    with pytest.raises(AnalysisResponseError, match='invalid_analysis_schema'):
        parse_analysis({'structured_output': [{'raw_message': {**result(), **patch}}]}, 4096)


def stub_analysis(monkeypatch, responses):
    calls, logs = [], []
    @contextmanager
    def connect(account):
        assert account == 'selected-llm'
        yield object()
    def run(connection, sql, params):
        calls.append((sql, params))
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return [{'response': response}]
    def log(*args, **kwargs):
        logs.append((args, kwargs))
        return {'status': args[4]}
    monkeypatch.setattr(complete, 'account_info', lambda ident: {
        'id': ident, 'source': 'snowflake', 'settings': {'model': 'selected-model'}})
    monkeypatch.setattr(workflow, 'connect', connect)
    monkeypatch.setattr(workflow, 'run', run)
    monkeypatch.setattr(workflow, 'log_call', log)
    state = {'llm_account': 'selected-llm', 'account': 'evidence-only', 'agent': 'cost',
             'tier': 'efficient', 'days': 1, 'area': 'overview', 'question': '',
             'evidence': {'records': [{'sentinel': 'all-records'}]}}
    return state, calls, logs


def test_truncation_retries_same_model_with_more_tokens(monkeypatch):
    state, calls, logs = stub_analysis(monkeypatch, [
        {'choices': [{'messages': '{"summary":"incomplete'}], 'usage': {'completion_tokens': 4096}},
        {'structured_output': [{'raw_message': result()}], 'usage': {'completion_tokens': 100}},
    ])
    response = complete.analyze_complete(state)
    assert len(calls) == 2
    assert "'max_tokens':4096" in calls[0][0]
    assert "'max_tokens':8192" in calls[1][0]
    assert all(params[0] == 'selected-model' for _, params in calls)
    assert all('response_format =>' in sql and 'all-records' in params[1] for sql, params in calls)
    assert logs[0][0][6] == 'output_truncated'
    assert response['result']['analysis_method'] == 'Snowflake Cortex'
    assert response['usage'] == [{'status': 'error'}, {'status': 'success'}]


def test_provider_diagnostics_never_disclose_raw_provider_message(monkeypatch):
    state, calls, logs = stub_analysis(monkeypatch, [RuntimeError('not authorized secret-token-sentinel')])
    with pytest.raises(ValueError) as error:
        complete.analyze_complete(state)
    assert 'permission_denied' in str(error.value)
    assert 'secret-token-sentinel' not in str(error.value)
    assert 'previous saved analysis' in str(error.value).lower()
    assert len(calls) == 1


def test_analysis_sql_binds_model_and_prompt():
    sql = analysis_sql()
    assert sql.count('%s') == 2 and 'response_format =>' in sql
    assert "'required'" in sql
    with pytest.raises(ValueError):
        analysis_sql(123)

def test_sql_null_retries_selected_model_without_fallback(monkeypatch):
    state,calls,logs=stub_analysis(monkeypatch,[None,{'structured_output':[{'raw_message':result()}]}])
    monkeypatch.setattr(complete.time,'sleep',lambda seconds:None)
    response=complete.analyze_complete(state)
    assert len(calls)==2
    assert all(params[0]=='selected-model' for _,params in calls)
    assert logs[0][0][6]=='empty_response'
    assert response['result']['model']=='selected-model'

def test_double_encoded_structured_response_is_supported():
    raw=json.dumps(json.dumps({'structured_output':[{'raw_message':result()}]}))
    assert parse_analysis(decode_envelope(raw),4096)==result()

def test_ai_timeout_profile_preserves_read_only_collection_profile(monkeypatch):
    import snowflake.connector
    from connections import accounts
    calls=[]
    monkeypatch.setattr(accounts,'one',lambda *args:{'source':'snowflake','identifier':'selected-account','settings':{'role':'GENAI_ROLE','user':'example'},'credentials':None})
    monkeypatch.setattr(snowflake.connector,'connect',lambda **kwargs:calls.append(kwargs) or object())
    accounts.connect_llm('selected-id');accounts.connect('selected-id')
    assert calls[0]['account']=='selected-account'
    assert calls[0]['network_timeout']==180
    assert calls[0]['session_parameters']['STATEMENT_TIMEOUT_IN_SECONDS']==300
    assert calls[1]['network_timeout']==60
    assert calls[1]['session_parameters']['STATEMENT_TIMEOUT_IN_SECONDS']==120

def test_public_model_metadata_matches_tier_and_explicit_override():
    from connections.accounts import public
    a={'settings':{},'credentials':'never-return-this'}
    assert public(a)['llm_models']['efficient'][0]=='claude-haiku-4-5'
    assert 'credentials' not in public(a)
    explicit=public({'settings':{'model':'approved-model'}})['llm_models']
    assert all(models==['approved-model'] for models in explicit.values())
