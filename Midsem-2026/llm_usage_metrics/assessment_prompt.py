"""Versioned, reviewable prompts used by every assessment inference call."""
from pathlib import Path
PROMPT_VERSION='astro-assessment-v2'
ROOT=Path(__file__).with_name('prompts')

def assessment_prompt(agent):
    if agent not in {'cost','governance','sre','knowledge_graph','executive'}:
        raise ValueError('Unknown assessment agent')
    return (ROOT/'shared.md').read_text(encoding='utf-8')+'\nAgent focus:\n'+(ROOT/(agent+'.md')).read_text(encoding='utf-8')
