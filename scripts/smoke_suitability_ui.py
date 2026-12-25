#!/usr/bin/env python3
"""Task 12 UI contract. Usage: .venv/bin/python scripts/smoke_suitability_ui.py

Suitability 1–4 are obsolete; 5 and later survive. A budget of 200 rounds
up to 300; 3300 caps at 3000. A stage-600 pass stays visible, and an
unsupported vision result displays no image input instead of a percentage.
Hand-derived UI expectations: entries for thought/extraction/image_analysis on one
model at 0.1/0.5/0.3 copy those three temperatures, regardless of the chosen entry.
Without a vision assignment its prior 0.7 stays. One running and one queued A job
plus one running B job produce "A: 1 running, 1 waiting · B: 1 running"; a paused
provider with 2 waiting jobs produces "DX10-01: paused, 2 waiting", and a paused
provider without jobs still renders its heading and Resume button.
The detail panel and badge contain the explicit settings; POST contains settings
and concurrency only, with no routing reference. Deletion must read disk
under the write lock, preserve capabilities and current history, and remove
obsolete raw answers. Node exercises actual rendering and start serialization.
Roleplay setup: #rpTemp has placeholder "not sent" and initial value 0.8;
selecting a model (combobox onChange or provider switch; after rpPrefill it is only shown)
copies a stored preset case-insensitively (temperature null -> empty, top_p,
repetition_penalty, thinking_budget 450 -> 600, extra_params) and renders
escaped "Preset: <source> · <note> · <updated_at>"; models without a preset
show the suit-outcome-warn warning; an empty #rpTemp posts temperature: null;
Save/Delete preset use inline confirmation with no native dialogs, and
rpSettingsText renders "temp not sent" plus escaped compact extra_params.
"""
import json
from types import SimpleNamespace
import subprocess
import tempfile
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import paths

with tempfile.TemporaryDirectory() as directory:
    paths.init(directory)
    paths.init_instance(Path(directory) / "instance")
    from app.core import model_capabilities as caps
    from app.routes import admin_settings as routes
    target = Path(directory) / "caps.json"
    outputs = Path(directory) / "outputs.json"
    old = {"tested_suitability": {"scorer_version": "suitability-4"}}
    new = {"tested_suitability": {"scorer_version": "suitability-5"}}
    data = {"models": {"demo": {"vision": True}}, "suitability": {"old": old, "new": new},
            "suitability_history": {"old": [old], "new": [old, new]}}
    with patch.object(caps, "_caps_path", return_value=target), patch.object(caps, "_outputs_path", return_value=outputs):
        target.write_text(json.dumps(data))
        outputs.write_text(json.dumps({"outputs": {"old": {}, "new": {"scorer_version": "suitability-5"}},
                                       "history": {"new": [{"scorer_version": "suitability-4"}, {"scorer_version": "suitability-5"}]}}))
        caps.invalidate_cache()
        assert set(caps.get_all_suitability()) == {"new"}
        # A fresh disk entry must survive even after the read cache was filled.
        data["suitability"]["fresh"] = new
        target.write_text(json.dumps(data))
        routes.llm_suitability_delete_old(user=None)
        saved = json.loads(target.read_text())
        assert set(saved["suitability"]) == {"new", "fresh"}
        assert saved["models"] == data["models"]
        assert saved["suitability_history"] == {"new": [new]}
        raw = json.loads(outputs.read_text())
        assert set(raw["outputs"]) == {"new"}
        assert raw["history"] == {"new": [{"scorer_version": "suitability-5"}]}
        with patch("app.core.model_suitability.load_cases", return_value={"cases": []}):
            caps.save_raw_outputs("new", {"scorer_version": "suitability-5", "cases": {}})
            caps.save_suitability("new", new)
            record = caps.get_all_suitability()["new"]
            first_id = record["tested_suitability"]["diagnostic_run_id"]
            assert first_id == caps.get_suitability_outputs("new")["run_id"]
            caps.save_raw_outputs("new", {"scorer_version": "suitability-5", "cases": {}})
            assert first_id != caps.get_suitability_outputs("new")["run_id"]
            assert first_id == caps.get_suitability_outputs("new", first_id)["run_id"]
        caps.invalidate_cache()
    summary = {"scorer_version": "suitability-5", "fixture_version": "original", "diagnostic_run_id": "first",
               "checks": [{"id": "failure", "ok": False}]}
    fixture = {"fixture_version": "changed", "cases": [{"id": "failure", "system": "wrong prompt", "user": "wrong"}]}
    raw = {"run_id": "second", "cases": {"failure": [{"content": "wrong answer"}]},
           "prompts": {"failure": {"system": "wrong prompt", "user": "wrong"}}}
    with patch.object(caps, "get_all_suitability", return_value={"new": {"tested_suitability": summary}}), patch.object(
            caps, "get_suitability_outputs", return_value=raw), patch(
            "app.core.model_suitability.load_cases", return_value=fixture):
        status = routes.llm_suitability_test_status("saved:new", user=None)
        check = status["summary"]["checks"][0]
        assert check["runs"] == [] and not check["prompt"]["system"]
        raw["run_id"] = "first"
        raw["prompts"]["failure"] = {"system": "actual system", "user": "actual user"}
        status = routes.llm_suitability_test_status("saved:new", user=None)
        assert status["summary"]["checks"][0]["prompt"]["system"] == "actual system"
    # Running detail must retain this job's own prompts and answers.
    live_check = {"id": "failure", "ok": False, "prompt": {"system": "live system", "user": "live user"},
                  "runs": [{"content": "live answer"}]}
    with patch("app.core.model_suitability.get_job", return_value={
            "model": "P::M", "status": "running", "checks": [live_check]}), patch.object(
            caps, "get_suitability_outputs", return_value={}), patch(
            "app.core.model_suitability.load_cases", return_value=fixture):
        status = routes.llm_suitability_test_status("live", user=None)
        assert status["checks"][0]["prompt"]["system"] == "live system"
        assert status["checks"][0]["runs"][0]["content"] == "live answer"
    # The queue lists waiting/running jobs and every ended one, however long
    # ago, until it is dismissed (an ended test used to drop out after ten
    # minutes and looked as if it had never run).
    jobs = [{"job_id": j, "position": 0, "model": "m", "status": st, "finished_ago_s": ago,
             "summary": {"scorer_version": "suitability-5"} if st == "done" else {}}
            for j, st, ago in (("run", "running", None), ("wait", "queued", None),
                               ("fresh", "done", 599.0), ("stale", "done", 601.0),
                               ("err", "error", 30.0))]
    with patch("app.core.model_suitability.list_jobs", return_value=jobs), patch.object(
            caps, "get_all_suitability", return_value={"P::m": {"tested_suitability": summary}}):
        listed = [j["job_id"] for j in routes.llm_suitability_test_jobs(user=None)["jobs"]]
    assert listed == ["run", "wait", "fresh", "stale", "err"], listed
    # Model table: what a llama-swap /models entry reports, name-derived
    # parameter size, and the fill order stored > last test > provider.
    from app.core.provider import _reported_capabilities, _parameter_size_from_name
    swap = {"id": "gemma-4-26b-a4b-it-q6-k", "capabilities": {"function_calling": True, "vision": True},
            "meta": {"llamaswap": {"quantization": "q6-k"}}}
    assert _reported_capabilities(swap) == {"vision": True, "tool_calling": True, "quantization": "q6-k", "slots": None}
    text_only = {"id": "granite-switch-4.1-8b-bf16", "architecture": {"input_modalities": ["text"]}}
    assert _reported_capabilities(text_only) == {"vision": False, "tool_calling": None, "quantization": "", "slots": None}
    assert _reported_capabilities({"id": "x", "supported_parameters": ["tools"]})["tool_calling"] is True
    assert _reported_capabilities({"id": "gpt-4o"}) == {"vision": None, "tool_calling": None, "quantization": "", "slots": None}
    for name, size in (("gemma-4-26b-a4b-it", "26B-A4B"), ("granite-switch-4.1-8b-bf16", "8B"),
                       ("together/Qwen/Qwen3.5-9B", "9B"), ("lfm3-1.7b-bf16", "1.7B"), ("gpt-4o", "")):
        assert _parameter_size_from_name(name) == size, (name, _parameter_size_from_name(name))
    stored_no = {"vision": False, "tool_calling": None}
    assert caps.prefill_from_provider(stored_no, {"vision": True, "tool_calling": True}) == ["tool_calling"]
    assert stored_no == {"vision": False, "tool_calling": True}
    from app.routes import admin as admin_routes
    listed = {"P": {"models": [
        {"name": "seen-images", "vision": False, "tool_calling": None},
        {"name": "text-only", "vision": False, "tool_calling": True}]}}
    suits = {"p::seen-images": {"tested_suitability": {"scorer_version": "suitability-5", "vision": {"rate": 1.0}}},
             # A disabled/offline provider lists no models; its saved result still gets a row.
             "off::tested-elsewhere": {"tested_score": "9/16", "tested_suitability": {
                 "scorer_version": "suitability-5", "model": "Off::tested-elsewhere", "vision": "not_supported"}}}
    manager = SimpleNamespace(list_all_models=lambda: listed)
    with patch.object(admin_routes, "get_provider_manager", return_value=manager), patch.object(
            admin_routes, "get_all_suitability", return_value=suits), patch.object(
            admin_routes, "get_model_capabilities", side_effect=lambda name: {"vision": None, "tool_calling": None}), patch.object(
            admin_routes, "get_all_capabilities", return_value={}):
        rows = {m["name"]: m for m in admin_routes.model_capabilities_data()["models"]}
    assert rows["seen-images"]["capabilities"]["vision"] is True and rows["seen-images"]["reported"] == {"vision": "test"}
    assert rows["text-only"]["capabilities"]["vision"] is False
    assert rows["seen-images"]["listed"] is True
    off = rows["tested-elsewhere"]
    assert (off["provider"], off["listed"], off["has_result"], off["capabilities"]["tested_score"]) == \
        ("Off", False, True, "9/16"), off
    assert rows["text-only"]["reported"] == {"vision": "provider", "tool_calling": "provider"}
print("Suitability UI old-result filtering, deletion and exact diagnostic identity OK")
subprocess.run(["node", "--check", "static/admin/models.js"], check=True)
source = Path("static/admin/models.js").read_text()
subprocess.run(["node", "-e", r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const elements = new Map();
const el = id => { if (!elements.has(id)) elements.set(id, {value:'', innerHTML:'', textContent:'', checked:false}); return elements.get(id); };
const ctx = {document:{getElementById:el}, setTimeout:()=>0, clearTimeout:()=>{}, console};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('static/admin/models.js','utf8').replace(/loadData\(\);\s*suitInit\(\);\s*$/, ''), ctx);
ctx.suitRenderJob({status:'done', summary:{scorer_version:'suitability-5', verdict:'no - speed', tool:'9/10',helper:'8/10',vision:{rate:1},speed:{tools:{median_latency_s:2,tok_s:30}},projected_turn_s:25,live_play:true,checks:[]}});
assert(el('suitDetailStatus').innerHTML.includes('no - speed'));
assert(el('suitDetailStatus').innerHTML.includes('measured under live play'));
assert(ctx.testBadge({tested_score:'1/1',tested_verdict:'yes',tested_suitability:{scorer_version:'suitability-5'}}).includes('yes'));
assert(ctx.testBadge({tested_score:'1/1',tested_suitability:{scorer_version:'suitability-4'}}).includes('none'));
const rich = ctx.testBadge({tested_score:'13/16',tested_verdict:'no - tools',tested_suitability:{scorer_version:'suitability-5',
    model:'Evo::gemma',tool:'9/11',helper:'2/3',vision:{rate:1},projected_turn_s:18.7,speed:{tools:{median_latency_s:3.8}}}});
assert(rich.includes('13/16 · no - tools'), rich);
const fast = ctx.speedCell({tested_suitability:{scorer_version:'suitability-5',verdict:'no - tools',projected_turn_s:18.74,
    speed:{tools:{median_latency_s:3.8},helpers:{median_latency_s:6.97}}}});
assert(fast.includes('speed-turn fast') && fast.includes('18.7 s/turn') && fast.includes('tools 3.8 s · helpers 6.97 s'), fast);
assert(ctx.speedCell({tested_suitability:{scorer_version:'suitability-5',verdict:'no - speed',projected_turn_s:107}}).includes('speed-turn slow'));
const both = ctx.speedCell({tested_suitability:{scorer_version:'suitability-5',verdict:'no - tools',speed_ok:false,max_turn_seconds:20,projected_turn_s:31}});
assert(both.includes('speed-turn slow') && both.includes('limit 20 s'), both);
assert(ctx.speedCell({tested_suitability:{scorer_version:'suitability-4',projected_turn_s:5}}).includes('none'));
assert.strictEqual(ctx.getSortValue({capabilities:{}}, 'speed'), Number.MAX_VALUE);
const shown = ctx.capToggle('m', 'vision', false, 'provider');
assert(shown.includes('cap-reported') && shown.includes('Reported by the provider') && shown.includes('data-value="true"'), shown);
assert(ctx.capToggle('m', 'vision', true, 'test').includes('From the last test'));
assert(!ctx.capToggle('m', 'vision', true).includes('cap-reported'));
assert(rich.includes('Tools 9/11 · Helpers 2/3 · Vision 100%'), rich);
assert(rich.includes("suitShowSaved('Evo::gemma')"), rich);
ctx.suitRenderJob({status:'done',summary:{scorer_version:'suitability-5',verdict:'no - tools',checks:[{ok:false,group:'tools',task:'thought',prompt:{system:'<system>',user:'user text'},runs:[{content:'<answer>'}]}]}});
assert(el('suitProgress').innerHTML.includes('&lt;system&gt;'));
assert(el('suitProgress').innerHTML.includes('&lt;answer&gt;'));
assert(el('suitProgress').innerHTML.includes('<details>'));
// Hand expectation: three stored run checks, all truncated, give 3/3 even without summary counts.
const cutoff = {scorer_version:'suitability-5',settings:{thinking:false,max_tokens:900},thinking_runs:3,reasoning_tokens_median:216,
    checks:[{id:'facts_only',ok:false,run_checks:[{ok:false,truncated:true},{ok:false,truncated:true},{ok:false,truncated:true}],
    runs:[{content:'',finish_reason:'length',usage:{reasoning_tokens:216}}]}]};
assert(ctx.testBadge({tested_suitability:cutoff}).includes('3/3 cut off'));
assert(ctx.testBadge({tested_suitability:cutoff}).includes('thinks (3 runs)'));
ctx.suitRenderJob({status:'done',summary:cutoff});
assert(el('suitDetailStatus').innerHTML.includes('suit-warn'));
assert(el('suitDetailStatus').innerHTML.includes('3 of 3 answers were cut off'));
assert(el('suitProgress').innerHTML.includes('cut off 3/3'));
assert(el('suitProgress').innerHTML.includes('cut off at the token limit - 216 reasoning tokens'));
// One capped run among two runs shows 1/2; reported median 40 sits beside speed.
ctx.suitRenderJob({status:'done',summary:{scorer_version:'suitability-5',speed:{tools:{reasoning_tokens_median:40}},checks:[
    {ok:false,group:'tools',budget_hits:1,run_checks:[{},{}],runs:[{content:'answer',budget_hit:true},{content:'other'}]}]}});
assert(el('suitProgress').innerHTML.includes('budget hit 1/2'));
assert(el('suitProgress').innerHTML.includes('(thinking capped at the budget, answer continued)'));
assert(el('suitDetailStatus').innerHTML.includes('reasoning median 40 tokens'));
assert(ctx.suitSettingsText({thinking:false}).includes('Thinking: off'));
const entries = [
    {index:0,provider:'P',model:'M',temperature:0.1,tasks:[{task:'thought',order:0}]},
    {index:1,provider:'P',model:'M',temperature:0.5,tasks:[{task:'extraction',order:0}]},
    {index:2,provider:'P',model:'M',temperature:0.3,tasks:[{task:'image_analysis',order:0}]},
    {index:3,provider:'P',model:'M',temperature:0.9,enabled:false,tasks:[{task:'image_analysis'}]},
];
const tasks = {tools:['thought'],helpers:['extraction'],vision:['image_analysis']};
const copied = ctx.suitPrefillTemperatures(entries[1],entries,tasks,{tools:1,helpers:1,vision:0.7});
assert.strictEqual(JSON.stringify(copied), JSON.stringify({tools:0.1,helpers:0.5,vision:0.3}));
const partial = ctx.suitPrefillTemperatures(entries[1],[entries[0],entries[1],entries[3]],tasks,{tools:1,helpers:1,vision:0.7});
assert.strictEqual(partial.vision,0.7);
// No enabled match: the chosen entry still supplies its own served group.
const fallback = ctx.suitPrefillTemperatures(entries[3],[entries[3]],tasks,{tools:0.1,helpers:0.5,vision:0.7});
assert.strictEqual(fallback.vision,0.9);
ctx.prefillEntries = entries;
vm.runInContext('suitEntries = prefillEntries; suitGroupTasks = {tools:["thought"], helpers:["extraction"], vision:["image_analysis"]}; suitCombobox = {reload:()=>{}};',ctx);
entries[1].repetition_penalty=1.03;entries[1].max_tokens=1200;entries[1].chat_template='<template>';
entries[1].thinking='on';entries[1].thinking_budget=200;entries[1].extra_params={nested:{test:true}};
el('suitPrefill').value='1';ctx.suitPrefill();
assert.strictEqual(el('suitProvider').value,'P');assert.strictEqual(el('suitModel').value,'M');
assert.strictEqual(el('suitTempTools').value,0.1);assert.strictEqual(el('suitTempHelpers').value,0.5);assert.strictEqual(el('suitTempVision').value,0.3);
assert.strictEqual(el('suitPenalty').value,1.03);assert.strictEqual(el('suitMaxTokens').value,1200);
assert.strictEqual(el('suitChatTemplate').value,'<template>');for (const group of ['Tools','Helpers','Vision']) { assert.strictEqual(el('suitThinkingMax'+group).value,300); }
assert.strictEqual(JSON.parse(el('suitExtraParams').value).nested.test,true);
assert.strictEqual(el('suitPrefill').value,'');
entries[1].max_tokens=2000;assert.strictEqual(el('suitMaxTokens').value,1200);
for (const mode of ['off','task']) {
    entries[1].thinking=mode;el('suitPrefill').value='1';ctx.suitPrefill();
    for (const group of ['Tools','Helpers','Vision']) {
        assert.strictEqual(el('suitThinkingMax'+group).value,0);
    }
}
entries[1].thinking='on';entries[1].thinking_budget=3300;el('suitPrefill').value='1';ctx.suitPrefill();assert.strictEqual(el('suitThinkingMaxTools').value,3000);

assert.strictEqual(ctx.suitQueueSummary([{model:'A::one',status:'running'},{model:'A::two',status:'queued'},{model:'B::one',status:'running'}]),'A: 1 running, 1 waiting · B: 1 running');
assert.strictEqual(ctx.suitQueueSummary([{model:'DX10-01::a',status:'queued'},{model:'DX10-01::b',status:'queued'}],['DX10-01']),'DX10-01: paused, 2 waiting');
assert.strictEqual(ctx.suitQueueSummary([],['DX10-01']),'DX10-01: paused');
assert.strictEqual(ctx.suitQueueSummary([]),'Queue empty');
assert.strictEqual(ctx.suitQueueSummary([{model:'A::one',status:'done'}]),'A: idle');
const settings = {temperature:{tools:0.1,helpers:0.5,vision:0.3},max_tokens:900,thinking:false,repetition_penalty:1.03,chat_template:'<template>',extra_params:{foo:'<bar>'}};
ctx.suitRenderJob({status:'running',model:'P::M',settings,checks:[]});
assert.strictEqual(el('suitDetail').hidden,false);
assert(el('suitSettings').innerHTML.includes('Max tokens: 900'));
assert(el('suitSettings').innerHTML.includes('&lt;template&gt;'));
assert(el('suitSettings').innerHTML.includes('&lt;bar&gt;'));
const settingsBadge = ctx.testBadge({tested_suitability:{scorer_version:'suitability-5',settings}});
assert(settingsBadge.includes('Temperatures: tools 0.1'));
assert(settingsBadge.includes('repetition_penalty') && settingsBadge.includes('&lt;template&gt;'));
el('suitProvider').value='P'; el('suitModel').value='M'; el('suitConcurrency').value='2';
el('suitTempTools').value='0.1';el('suitTempHelpers').value='0.5';el('suitTempVision').value='0.3';
el('suitMaxTokens').value='900';for (const group of ['Tools','Helpers','Vision']) { el('suitThinkingMax'+group).value='0'; }el('suitExtraParams').value='{}';
ctx.suitPoll=()=>{}; ctx.suitJobsRefresh=()=>{};
ctx.fetch=async (url,options)=>{const body=JSON.parse(options.body);assert.strictEqual(body.concurrency,2);assert.strictEqual(JSON.stringify(body.settings.temperature),JSON.stringify({tools:0.1,helpers:0.5,vision:0.3}));assert.strictEqual(JSON.stringify(body.settings.thinking_max),JSON.stringify({tools:0,helpers:0,vision:0}));assert(!('thinking' in body.settings));assert(!('thinking_budget' in body.settings));assert.strictEqual(Object.keys(body).sort().join(','),'concurrency,model,provider,settings');return {ok:true,json:async()=>({job_id:'one'})};};
assert.strictEqual(ctx.suitSettingsText({thinking:{tools:true,helpers:false,vision:false},thinking_budget:{tools:200}}).includes('Thinking: tools on (budget 200), helpers off, vision off'),true);
assert.strictEqual(ctx.suitThinkingText({thinking_runs:3,thinking_leak_runs:0,settings:{thinking:{tools:true}}}), '');
assert(ctx.suitThinkingText({thinking_runs:3,thinking_leak_runs:1,settings:{thinking:{tools:true}}}).includes('although thinking was off'));
assert(ctx.suitSettingsText({thinking_max:{tools:600,helpers:0,vision:900}}).includes('tools thinking up to 600'));
ctx.suitRenderJob({status:'done',model:'P::M',summary:{scorer_version:'suitability-5',vision:'not_supported',thinking:{tools:{score_off:'1/3',score_at_budget:'1/3',candidate_budget:600,recommended:{thinking:false,thinking_budget:null},stopped:'thinking_ineffective'}},checks:[{id:'X',ok:true,stage:600,stages:[{budget:0},{budget:300},{budget:600}]},{id:'Y',ok:false,stage:null,stages:[{budget:0},{budget:900}]}]}});
assert(el('suitProgress').innerHTML.includes('passed at 600'));
assert(el('suitProgress').innerHTML.includes('failed up to 900'));
assert(el('suitDetailStatus').innerHTML.includes('Off 1/3 · at 600 1/3'));
assert(el('suitDetailStatus').innerHTML.includes('thinking had no effect'));
assert(el('suitDetailStatus').innerHTML.includes('no image input'));
const applyBadge = caps => ctx.testBadge({tested_suitability:{scorer_version:'suitability-5',model:'P::<M>',...caps}});
assert(applyBadge({thinking:{tools:{}}}).includes("suitApplyOpen('P::&lt;M&gt;')"));
assert(!applyBadge({}).includes('suitApplyOpen'));
assert(!applyBadge({thinking:{tools:{}},infra:{reason:'down'}}).includes('suitApplyOpen'));
assert(ctx.suitThinkingSummary({thinking:{tools:{score_off:'0/1',stopped:'budget_unenforceable'}}}).includes('the model keeps thinking after the budget'));
ctx.suitRenderJob({status:'done',apply_available:false,model:'P::M',summary:{scorer_version:'suitability-5',thinking:{},checks:[{ok:true,stage:0,stages:[{budget:0}]}]}});
assert(el('suitProgress').innerHTML.includes('passed without thinking'));
// A stage pass remains a pass even when the fixed recommended setting fails.
ctx.suitRenderJob({status:'done',model:'P::M',summary:{scorer_version:'suitability-5',thinking:{tools:{recommended:{thinking:false,thinking_budget:null}}},checks:[{id:'tie-X',group:'tools',ok:true,stage:600,stages:[{budget:0},{budget:600}],recommended_ok:false,runs:[{content:'deciding pass'}],recommended_runs:[{content:'<off failure>'}]}]}});
assert(el('suitProgress').innerHTML.includes('<b>Passed · tools · tie-X</b>'));
assert(el('suitProgress').innerHTML.includes('At recommended setting (off): failed'));
assert(el('suitProgress').innerHTML.includes('&lt;off failure&gt;'));
ctx.suitRenderJob({status:'done',model:'P::M',summary:{scorer_version:'suitability-5',thinking:{tools:{recommended:{thinking:true,thinking_budget:600}}},checks:[{id:'verification-Y',group:'tools',ok:true,stage:0,stages:[{budget:0}],recommended_ok:false,verification:{budget:600,ok:false},runs:[{content:'deciding pass'}],recommended_runs:[{content:'<verification failure>'}]}]}});
assert(el('suitProgress').innerHTML.includes('<b>Passed · tools · verification-Y</b>'));
assert(el('suitProgress').innerHTML.includes('passed without thinking'));
assert(el('suitProgress').innerHTML.includes('At recommended setting (budget 600): failed'));
assert(el('suitProgress').innerHTML.includes('Recommended-setting answer(s)'));
assert(el('suitProgress').innerHTML.includes('&lt;verification failure&gt;'));

ctx.suitStart().then(()=>{assert(!el('suitStatus').textContent.startsWith('Error:')); console.log('Suitability UI prefill, queue summary, settings detail, escaping and explicit POST OK');});
"""], check=True)

subprocess.run(["node", "-e", r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const elements=new Map();
const el=id=>{if(!elements.has(id))elements.set(id,{innerHTML:'',textContent:''});return elements.get(id);};
const ctx={document:{getElementById:el},setTimeout:()=>0,clearTimeout:()=>{},console};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('static/admin/models.js','utf8').replace(/loadData\(\);\s*suitInit\(\);\s*$/, ''),ctx);
const settings={max_tokens:900};
// Hand-derived: one interrupted job is visible in the collapsed header;
// Discard first arms an inline question, and recovery sends POST then refreshes.
const queueRefresh = ctx.suitJobsRefresh;
const interrupted = [{job_id:'saved',model:'P::<M>',provider:'P',status:'interrupted',settings}];
ctx.fetch=async()=>({ok:true,json:async()=>({jobs:interrupted})});
(async()=>{
    await queueRefresh();
    assert.strictEqual(el('suitQueueBox').open,false);
    assert.strictEqual(el('suitInterruptedNotice').hidden,false);
    assert(el('suitInterruptedNotice').innerHTML.includes('1 tests were interrupted by a server restart'));
    assert(el('suitInterruptedNotice').innerHTML.includes('Resume'));
    assert(el('suitInterruptedNotice').innerHTML.includes('Discard'));
    assert(!el('suitInterruptedNotice').innerHTML.includes('Discard interrupted tests?'));
    assert(el('suitQueue').innerHTML.includes('Interrupted'));
    assert(el('suitQueue').innerHTML.includes('&lt;M&gt;'));
    assert(el('suitQueue').innerHTML.includes('Max tokens: 900'));
    assert(el('suitQueue').innerHTML.includes('suitCancel'));
    assert(el('suitQueue').innerHTML.includes("suitPause('P',true,this)"));
    assert(el('suitQueue').innerHTML.includes('>Pause</button>'));
    assert(!el('suitQueue').innerHTML.includes('>paused<'));
    // A paused provider without jobs still renders as a group with Resume.
    ctx.fetch=async()=>({ok:true,json:async()=>({jobs:[],paused:['DX::<P>\'']})});
    await queueRefresh();
    assert.strictEqual(el('suitQueueSummary').textContent,'DX::<P>\': paused');
    assert(el('suitQueue').innerHTML.includes('DX::&lt;P&gt;&#39;'));
    assert(el('suitQueue').innerHTML.includes('paused'));
    assert(el('suitQueue').innerHTML.includes('>Resume</button>'));
    assert(el('suitQueue').innerHTML.includes("suitPause('DX::&lt;P&gt;\\&#39;',false,this)"));
    for (const [pause, action] of [[true,'pause'],[false,'unpause']]) {
        let refreshed=false;
        const btn={disabled:false};
        ctx.suitJobsRefresh=async()=>{refreshed=true;};
        ctx.fetch=async(url,options)=>{
            assert.strictEqual(url,'/admin/settings/llm-suitability-test/'+action);
            assert.strictEqual(options.method,'POST');
            assert.deepStrictEqual(JSON.parse(options.body),{provider:'DX'});
            return {ok:true};
        };
        await ctx.suitPause('DX',pause,btn);
        assert(refreshed);
    }
    const failBtn={disabled:false};
    ctx.fetch=async()=>({ok:false,status:500});
    await ctx.suitPause('DX',true,failBtn);
    assert.strictEqual(el('suitStatus').textContent,'Pause failed: HTTP 500');
    assert.strictEqual(failBtn.disabled,false);
    vm.runInContext('suitDiscardArmed=true',ctx);
    ctx.suitInterruptedNotice(interrupted);
    assert(el('suitInterruptedNotice').innerHTML.includes('Discard interrupted tests?'));
    for (const action of ['resume','discard-interrupted']) {
        let refreshed=false;
        ctx.suitJobsRefresh=async()=>{refreshed=true;};
        ctx.fetch=async(url,options)=>{
            assert.strictEqual(url,'/admin/settings/llm-suitability-test/'+action);
            assert.strictEqual(options.method,'POST');return {ok:true};
        };
        await ctx.suitInterruptedAction(action);
        assert(refreshed);
    }
    ctx.suitInterruptedNotice([]);
    assert.strictEqual(el('suitInterruptedNotice').hidden,true);
    console.log('Suitability interrupted header, rows, inline confirmation and recovery POST OK');
})().catch(error=>{console.error(error);process.exitCode=1;});

"""], check=True)

# Hand-derived dialog contract: unsupported vision skips, a mixed entry warns,
# and an outdated revision is shown without reporting a successful save.
subprocess.run(["node", "-e", r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const elements=new Map();const el=id=>{if(!elements.has(id))elements.set(id,{value:'',innerHTML:'',textContent:''});return elements.get(id);};
const ctx={document:{getElementById:el},setTimeout:()=>0,clearTimeout:()=>{},console};vm.createContext(ctx);
vm.runInContext(fs.readFileSync('static/admin/models.js','utf8').replace(/loadData\(\);\s*suitInit\(\);\s*$/,''),ctx);
(async()=>{
 const data={model:'P::<M>',revision:'r1',vision:'not_supported',settings:{temperature:{tools:0.1},max_tokens:900,chat_template:'<template>',extra_params:{x:'<y>'}},thinking:{tools:{score_off:'1/2',recommended:{thinking:true,thinking_budget:600}},helpers:{score_off:'0/0',recommended:{thinking:false,thinking_budget:null}}},entries:[{index:2,name:'<mixed>',groups:['tools','helpers'],warnings:{tools:'Also changes helpers'}}]};
 ctx.fetch=async url=>{assert(url.includes('apply?model=P%3A%3A%3CM%3E'));return {ok:true,json:async()=>data};};
 await ctx.suitApplyOpen('P::<M>');
 assert(el('suitApplyDialog').innerHTML.includes('&lt;mixed&gt;'));
 assert(el('suitApplyDialog').innerHTML.includes('&lt;template&gt;'));
 assert(el('suitApplyDialog').innerHTML.includes('budget 600'));
 assert(el('suitApplyDialog').innerHTML.includes('value="skip" selected'));
 el('suitApplyTargettools').value='2';ctx.suitApplyWarning('tools');assert.strictEqual(el('suitApplyWarningtools').textContent,'Also changes helpers');
 el('suitApplyTargethelpers').value='new';el('suitApplyTargetvision').value='skip';
 ctx.fetch=async(url,options)=>{const body=JSON.parse(options.body);assert.deepStrictEqual(body,{model:'P::<M>',base_revision:'r1',groups:{tools:{target:'entry',index:2},helpers:{target:'new'},vision:{target:'skip'}}});return {status:409};};
 const button={};await ctx.suitApplySave(button);assert.strictEqual(el('suitApplyStatus').textContent,'Settings changed meanwhile — reload');assert.strictEqual(button.disabled,false);
 ctx.loadData=()=>{};ctx.fetch=async()=>({ok:true,json:async()=>({revision:'r2',entries:[{},{}]})});await ctx.suitApplySave(button);assert(el('suitApplyStatus').textContent.includes('Applied to 2'));
 // Hand-derived: thought 2 + chat-state 1 + extraction 3 = 6, below 20;
 // budget thought 25 gives 29, above 20. Missing extraction is unknown.
 data.options={max_turn_seconds:20,turn_tasks:['thought','extraction_chat_state','extraction'],
 tools:{recommended:'budget',off:{setting:'off',score:'1/2',median_latency_s:2,task_medians:{thought:2}},budget:{setting:'budget',thinking_budget:300,score:'2/2',median_latency_s:25,task_medians:{thought:25}}},
 helpers:{recommended:'off',off:{setting:'off',score:'2/2',median_latency_s:2,task_medians:{extraction_chat_state:1,extraction:3}}}};
 data.thinking.helpers.score_off='2/2';
 ctx.fetch=async()=>({ok:true,json:async()=>data});await ctx.suitApplyOpen();
 const html=el('suitApplyDialog').innerHTML;
 assert(html.includes('type="radio"') && html.includes('Without thinking'));
 assert(html.includes('Thinking budget 300') && html.includes('(recommended)'));
 assert(html.includes('onchange="suitApplyTurnTime()"'));
 el('suitApplySettingtoolsbudget').checked=true;ctx.suitApplyTurnTime();
 assert(el('suitApplyTurnTime').textContent.includes('29.0 s / maximum 20 s'));
 assert.strictEqual(el('suitApplyTurnTime').className,'suit-warn');
 el('suitApplySettingtoolsbudget').checked=false;el('suitApplySettingtoolsoff').checked=true;ctx.suitApplyTurnTime();
 assert(el('suitApplyTurnTime').textContent.includes('6.0 s / maximum 20 s'));
 assert.strictEqual(el('suitApplyTurnTime').className,'');
 ctx.fetch=async(url,options)=>{const body=JSON.parse(options.body);assert.strictEqual(body.groups.tools.setting,'off');assert.strictEqual(body.groups.helpers.setting,'off');return {ok:true,json:async()=>({revision:'r3',entries:[]})};};
 await ctx.suitApplySave({});
 delete data.options.helpers.off.task_medians.extraction;ctx.suitApplyTurnTime();
 assert(el('suitApplyTurnTime').textContent.includes('unknown - a task has no timing'));
 assert.strictEqual(el('suitApplyTurnTime').className,'suit-warn');
 ctx.suitApplyClose();assert.strictEqual(el('suitApplyDialog').hidden,true);
 console.log('Suitability apply dialog targets, warning, escaping, stale revision and save OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""], check=True)

subprocess.run(["node", "--check", "static/admin/models-rp.js"], check=True)
from app.routes.admin import _build_models_html
models_html = _build_models_html()
assert 'id="rpTemp" type="number" min="0" max="2" step="0.05" value="0.8" placeholder="not sent"' in models_html
assert 'id="rpPresetInfo"' in models_html
assert 'id="rpPresetSource"' in models_html and 'id="rpPresetNote"' in models_html

subprocess.run(["node", "-e", r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const elements=new Map();
function makeEl(id){
    const obj={id,value:'',innerHTML:'',textContent:'',className:'',hidden:false,disabled:false,
        attrs:{},events:{},children:[],options:[],
        setAttribute(k,v){this.attrs[k]=v;},removeAttribute(k){delete this.attrs[k];},
        addEventListener(k,fn){this.events[k]=fn;},scrollIntoView(){}};
    let markup='';
    Object.defineProperty(obj,'innerHTML',{
        get(){return markup;},
        set(v){
            markup=String(v);
            this.children=Array.from(markup.matchAll(/role="option"/g),()=>({}));
        }
    });
    return obj;
}
const el=id=>{if(!elements.has(id))elements.set(id,makeEl(id));return elements.get(id);};
el('rpTemp').value='0.8';
el('rpMaxTokens').value='0';
el('rpConcurrency').value='3';
el('rpExtraParams').value='{}';
el('rpThinking').value='0';
el('rpThinking').options=[0,300,600,900,1200,1500,2000,3000].map(v=>({value:String(v)}));
el('rpPresetSource').value='card';

const presetsPayload={
    'dx10-01::qwen3.5-9b':{
        model:'DX10-01::Qwen3.5-9B',temperature:0.1,top_p:0.95,repetition_penalty:1.05,
        thinking_budget:450,extra_params:{presence_penalty:1.5},
        source:'card',note:'https://hf.co/qwen',updated_at:'2026-12-06T12:00:00+00:00'
    },
    'dx10-02::qwen3.5-9b':{
        model:'DX10-02::Qwen3.5-9B',temperature:null,top_p:null,repetition_penalty:null,
        thinking_budget:0,extra_params:{min_p:0.1},
        source:'<script>x</script>',note:'"><img src=x onerror=alert(1)>\'',updated_at:'2026-12-06T13:00:00+00:00'
    }
};
let postedRpStart=null, postedPresetSave=null, postedPresetDelete=null;
const ctx={
    window:{addEventListener(){}},
    document:{getElementById:el,querySelectorAll:()=>[],activeElement:null},
    setTimeout:()=>0,clearTimeout:()=>{},console,
    localStorage:{getItem:()=>null,setItem(){}},location:{hash:''},history:{replaceState(){}},
    fetch:async(url,options)=>{
        if(url==='/admin/settings/llm-sampler-presets' && (!options || !options.method)){
            return {ok:true,json:async()=>({presets:JSON.parse(JSON.stringify(presetsPayload))})};
        }
        if(url==='/admin/settings/llm-sampler-presets' && options?.method==='POST'){
            postedPresetSave=JSON.parse(options.body);
            return {ok:true,json:async()=>({preset:{model:postedPresetSave.provider+'::'+postedPresetSave.model,...postedPresetSave.preset,updated_at:'2026-12-06T14:00:00+00:00'}})};
        }
        if(url==='/admin/settings/llm-sampler-presets/delete'){
            postedPresetDelete=JSON.parse(options.body);
            return {ok:true,json:async()=>({deleted:true})};
        }
        if(url==='/admin/settings/providers-list') return {ok:true,json:async()=>({providers:['DX10-01','DX10-02'],disabled:[]})};
        if(url.startsWith('/admin/settings/providers/')) return {ok:true,json:async()=>({models:['Qwen3.5-9B','unlisted-model']})};
        if(url==='/admin/settings/llm-rp-test/cases') return {ok:true,json:async()=>({total:1,replies:1,anchors:1,cases:[]})};
        if(url==='/admin/settings/llm-rp-test/start'){
            postedRpStart=JSON.parse(options.body);
            return {ok:true,json:async()=>({job_id:'rp-1'})};
        }
        return {ok:true,json:async()=>({})};
    }
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('static/admin/model-combobox.js','utf8'),ctx);
vm.runInContext(fs.readFileSync('static/admin/models.js','utf8').replace(/loadData\(\);\s*suitInit\(\);\s*$/,''),ctx);
vm.runInContext(fs.readFileSync('static/admin/models-rp.js','utf8'),ctx);

(async()=>{
    await new Promise(r=>setTimeout(r,10));
    // Initial state without model shows warning with suit-outcome-warn class.
    assert(el('rpPresetInfo').className.includes('suit-outcome-warn'));
    assert(el('rpPresetInfo').innerHTML.includes("No sampler preset for this model: the form defaults are not the vendor&#39;s values."));

    // 1. Combobox model selection (case-insensitive) prefills from preset; budget 450 rounds up to 600.
    el('rpProvider').value='dx10-01';
    await ctx.rpLoadModels();
    el('rpModel').value='QWEN3.5-9B';
    el('rpModel').events.blur();
    assert.strictEqual(el('rpTemp').value,'0.1');
    assert.strictEqual(el('rpTopP').value,'0.95');
    assert.strictEqual(el('rpPenalty').value,'1.05');
    assert.strictEqual(el('rpThinking').value,'600');
    assert.deepStrictEqual(JSON.parse(el('rpExtraParams').value),{presence_penalty:1.5});
    assert.strictEqual(el('rpPresetSource').value,'card');
    assert.strictEqual(el('rpPresetNote').value,'https://hf.co/qwen');
    assert(el('rpPresetInfo').innerHTML.includes('Preset: card · https://hf.co/qwen · 2026-12-06T12:00:00+00:00'));
    assert(!el('rpPresetInfo').className.includes('suit-outcome-warn'));

    // 2. Selecting a model without preset shows suit-outcome-warn warning.
    el('rpModel').value='unlisted-model';
    el('rpModel').events.blur();
    assert(el('rpPresetInfo').className.includes('suit-outcome-warn'));
    assert(el('rpPresetInfo').innerHTML.includes('suit-outcome-warn'));
    assert(el('rpPresetInfo').innerHTML.includes("No sampler preset for this model: the form defaults are not the vendor&#39;s values."));
    assert.strictEqual(el('rpPresetDeleteWrap').innerHTML,'');

    // 3. Provider switch + picking same model name on DX10-02 loads null temperature -> empty #rpTemp,
    //    escapes note/source in #rpPresetInfo, and rpStart posts temperature: null.
    el('rpModel').value='QWEN3.5-9B';
    el('rpModel').events.blur();
    el('rpProvider').value='DX10-02';
    await ctx.rpLoadModels();
    assert(el('rpPresetInfo').className.includes('suit-outcome-warn'));
    el('rpModel').value='Qwen3.5-9B';
    el('rpModel').events.blur();
    assert.strictEqual(el('rpTemp').value,'');
    assert.strictEqual(el('rpTopP').value,'');
    assert.strictEqual(el('rpPenalty').value,'');
    assert.strictEqual(el('rpThinking').value,'0');
    assert.deepStrictEqual(JSON.parse(el('rpExtraParams').value),{min_p:0.1});
    const infoHtml=el('rpPresetInfo').innerHTML;
    assert(!infoHtml.includes('<script>') && !infoHtml.includes('<img'), infoHtml);
    assert(infoHtml.includes('&lt;script&gt;x&lt;/script&gt;') && infoHtml.includes('&quot;&gt;&lt;img src=x onerror=alert(1)&gt;&#39;'), infoHtml);

    el('rpJudgeProvider').value='DX10-01';
    el('rpJudgeModel').value='judge-m';
    ctx.rpSelectJob=()=>{};
    ctx.suitJobsRefresh=()=>{};
    await ctx.rpStart();
    assert(postedRpStart && postedRpStart.settings.temperature===null, JSON.stringify(postedRpStart));
    assert.deepStrictEqual(postedRpStart.settings.extra_params,{min_p:0.1});

    // 4. rpPrefill: the routing entry's own values stay (they are what is tested); the preset is only shown.
    vm.runInContext("suitEntries = [{index:0,name:'Chat',provider:'DX10-01',model:'Qwen3.5-9B',temperature:0.9,repetition_penalty:1.4,max_tokens:1200,chat_template:'TPL',thinking:'off',extra_params:{x:1}}];",ctx);
    el('rpPrefill').value='0';
    ctx.rpPrefill();
    assert.strictEqual(Number(el('rpTemp').value),0.9);
    assert.strictEqual(Number(el('rpPenalty').value),1.4);
    assert.strictEqual(el('rpThinking').value,'0');
    assert.deepStrictEqual(JSON.parse(el('rpExtraParams').value),{x:1});
    assert(el('rpPresetInfo').innerHTML.includes('Preset: card'));
    assert.strictEqual(Number(el('rpMaxTokens').value),1200);
    assert.strictEqual(el('rpChatTemplate').value,'TPL');

    // 5. Save as preset & inline Delete preset confirmation.
    el('rpTemp').value='';
    el('rpTopP').value='0.9';
    el('rpPenalty').value='';
    el('rpThinking').value='300';
    el('rpExtraParams').value='{"min_p":0.08}';
    el('rpPresetSource').value='provider_docs';
    el('rpPresetNote').value='vendor <doc>';
    await ctx.rpSavePreset();
    assert.deepStrictEqual(postedPresetSave,{
        provider:'DX10-01',model:'Qwen3.5-9B',
        preset:{temperature:null,top_p:0.9,repetition_penalty:null,thinking_budget:300,extra_params:{min_p:0.08},source:'provider_docs',note:'vendor <doc>'}
    });
    assert(el('rpPresetInfo').innerHTML.includes('Preset: provider_docs · vendor &lt;doc&gt; · 2026-12-06T14:00:00+00:00'));
    assert(el('rpPresetDeleteWrap').innerHTML.includes('Delete preset'));

    await ctx.rpDeletePreset({});
    assert.strictEqual(postedPresetDelete,null);
    assert(el('rpPresetDeleteWrap').innerHTML.includes('Delete this sampler preset?'));
    ctx.rpCancelDeletePreset();
    assert(!el('rpPresetDeleteWrap').innerHTML.includes('Delete this sampler preset?'));
    await ctx.rpDeletePreset({});
    await ctx.rpDeletePreset({});
    assert.deepStrictEqual(postedPresetDelete,{provider:'DX10-01',model:'Qwen3.5-9B'});
    assert(el('rpPresetInfo').className.includes('suit-outcome-warn'));

    // 6. rpSettingsText: null temperature -> "temp not sent", non-empty extra_params appended & escaped in HTML.
    const txt=ctx.rpSettingsText({temperature:null,max_tokens:0,thinking_budget:0,extra_params:{min_p:0.1,tag:'<x>'},judge:{provider:'J',model:'m'}});
    assert(txt.startsWith('temp not sent · max provider default · thinking off'), txt);
    assert(txt.includes('extra {"min_p":0.1,"tag":"<x>"}'), txt);
    vm.runInContext("allModels = [{provider:'P',name:'M',listed:true,rp_result:{overall:80,verdict:'yes',dimensions:{},speed:{},judge:{model:'jm',calibrated:true},settings:{temperature:null,max_tokens:0,thinking_budget:0,extra_params:{min_p:0.1,tag:'<x>'}},date:'2026-12-06'}}];",ctx);
    ctx.rpRenderTable();
    const rowHtml=el('rpBody').innerHTML;
    assert(rowHtml.includes('temp not sent') && rowHtml.includes('extra {&quot;min_p&quot;:0.1,&quot;tag&quot;:&quot;&lt;x&gt;&quot;}'), rowHtml);
    assert(!rowHtml.includes('<x>') && !rowHtml.includes('&amp;quot;'), rowHtml);
    console.log('Roleplay sampler presets prefill, warning, null temp POST, inline delete and escaping OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
"""], check=True)
