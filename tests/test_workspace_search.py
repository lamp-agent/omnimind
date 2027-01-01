"""Check the workbench's scoped requests and responses without any model calls."""

from __future__ import annotations

import json
import shutil
import subprocess
from contextlib import closing
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[1] / "src" / "omnimind" / "static"


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.attrs = {}
        self.sample = ""
        self.read_sample = False
        self.scripts = []
        self.styles = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if "id" in data:
            assert data["id"] not in self.ids
            self.ids.add(data["id"])
            self.attrs[data["id"]] = data
        if data.get("id") == "policySample":
            self.read_sample = True
        if tag == "script":
            assert "defer" in data
            self.scripts.append(data["src"])
        if tag == "link" and data.get("rel") == "stylesheet":
            self.styles.append(data["href"])

    def handle_data(self, data):
        if self.read_sample:
            self.sample += data

    def handle_endtag(self, tag):
        if tag == "pre":
            self.read_sample = False


def test_workspace_assets_are_local_and_loaded_before_startup():
    assets = Assets()
    assets.feed((STATIC / "index.html").read_text(encoding="utf8"))
    for src in (*assets.scripts, *assets.styles):
        assert src.startswith("/static/") and (STATIC / src.removeprefix("/static/")).is_file()
    assert "/static/workspace.css" in assets.styles
    for name in ("source-tools", "scoped-search"):
        assert assets.scripts.index(f"/static/{name}.js") < assets.scripts.index("/static/app.js")
    assert {
        "fileTag",
        "modeShortcuts",
        "ticket",
        "quotes",
        "quoteWords",
        "quoteVoiceHint",
        "lookupTags",
    } <= assets.ids
    grouping = assets.attrs["groupByDocument"]
    assert grouping["type"] == "checkbox" and "checked" not in grouping
    assert grouping["aria-controls"] == "output" and grouping["autocomplete"] == "off"
    voice = assets.attrs["quoteVoice"]
    assert "hidden" in assets.attrs["quoteVoiceControl"] and "disabled" in voice
    assert voice["aria-describedby"] == "quoteVoiceHint"
    assert voice["autocomplete"] == "off" and "maxlength" not in voice
    for match in ("literal", "han", "words"):
        option = assets.attrs["quote" + match.title()]
        assert option["type"] == "radio" and option["name"] == "quoteMatch"
        assert option["value"] == match and "disabled" in option
        assert ("checked" in option) == (match == "literal")


def run_ui(js, *, include_submit=False, **payload):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for workspace checks")
    app = (STATIC / "app.js").read_text(encoding="utf8")
    code = [
        (STATIC / "source-tools.js").read_text(encoding="utf8"),
        (STATIC / "scoped-search.js").read_text(encoding="utf8"),
        "const assert=require('node:assert/strict');",
        "const payload=" + json.dumps(payload) + ";",
    ]
    for name in (
        "selectedFiles",
        "reviewMatchesSelection",
        "updateTicketSummary",
        "openLookupSource",
        "lookupSource",
    ):
        start = app.index("function " + name + "(")
        code.append(app[start : app.index("\n}", start) + 2])
    if include_submit:
        start = app.index("const isSequence = ")
        code.append(app[start : app.index("\n\n", start)])
        start = app.index("const count = ")
        code.append(app[start : app.index("function clock(", start)])
        for name in ("changeGrouping", "canRegroup", "updateGroupHint", "appendGroupHint"):
            start = app.index(f"function {name}(")
            code.append(app[start : app.index("\n}", start) + 2])
        start = app.index("async function submit(")
        code.append(app[start : app.index("\n}", start) + 2])
    code.append(js)
    subprocess.run([node, "-"], input="\n".join(code), encoding="utf8", timeout=10, check=True)


def test_filter_combines_tags_file_type_and_free_text():
    run_ui(
        """
        const a={title:'手册',source:'Guide.pdf',modality:'pdf',tags:['X','v2']};
        const b={...a,tags:['X','v20']};
        const c={...a,tags:['x','v2']};
        const d={...a,modality:'image'};
        const files=[a,b,c,d];
        assert.deepEqual(selectedFiles(files,'pdf',['X','v2'],'guide'),[a]);
        assert.deepEqual(selectedFiles(files,'',['X','v2'],'手册'),[a,d]);
        assert.deepEqual(selectedFiles(files,'pdf',['X'],'v2'),[a,b]);
        assert.deepEqual(selectedFiles(files,'image',['v2'],'other'),[]);
        """
    )


def test_group_hint_repeats_the_search_by_file_and_back_without_changing_its_scope():
    run_ui(
        r"""
        let locale='zh-CN', searchJob, lastResults, focused, pending;
        const state={action:'find',scope:'旅行'}, requests=[], controls={};
        const $=id=>controls[id]??={value:'',classList:{add(){},contains:()=>true},
            replaceChildren(){},focus(){focused=id}};
        const t=(zh,en)=>locale==='en'?en:zh, collArg=()=>({collection:state.scope});
        const job=()=>new AbortController(), restricted=()=>false, window={scrollTo(){}};
        const el=(tag,props,...children)=>({tag,...props,children,setAttribute(k,v){this[k]=v}});
        const btn=(label,title,icon,run)=>el('button',{title,run},label);
        const div=()=>{}, small=()=>{}, icon=()=>{}, resetSearch=()=>{delete controls.groupHint};
        const renderResults=results=>appendGroupHint({append(hint){controls.groupHint=hint}},results);
        const checkbox=$('groupByDocument');
        checkbox.checked=false;
        checkbox.click=()=>{checkbox.checked=!checkbox.checked; pending=changeGrouping()};
        const hit=(id,document_id)=>({id,document_id,title:'Guide'});
        const segments=[hit('a1','a'),hit('a2','a'),hit('b1','b')];
        const files=[hit('a1','a'),hit('b1','b'),hit('c1','c')];
        const api=async(path,{json})=>{
          requests.push([path,json]);
          return json?.group_by==='document'?files:segments;
        };
        $('mode').value='lexical';
        $('query').value='  渡轮  ';
        $('momentScore').validity={valid:true};
        (async()=>{
          await submit('pdf');
          const body={query:'渡轮',collection:'旅行',limit:20,modalities:['pdf'],mode:'lexical'};
          assert.deepEqual(requests,[['/api/search',body]]);
          const [text,button]=controls.groupHint.children;
          assert.match(text.children[0],/3 个片段.*2 份文件/);
          assert.equal(button['aria-describedby'],text.id);
          assert.equal(button['aria-controls'],'output');
          $('query').value='新问题';
          updateGroupHint();
          assert(controls.groupHint.hidden);
          button.run();
          assert.equal(requests.length,1);
          $('query').value='渡轮';
          updateGroupHint();
          assert(!controls.groupHint.hidden);
          button.run();
          await pending;
          assert.equal(focused,'groupByDocument');
          assert(checkbox.checked);
          assert.deepEqual(requests[1],['/api/search',{...body,group_by:'document'}]);
          assert.deepEqual(lastResults.result,files);
          locale='en';
          renderResults(lastResults);
          const [summary,reverse]=controls.groupHint.children;
          assert.match(summary.children[0],/3 files/);
          assert.match(reverse.title,/segment/);
          assert.equal(requests.length,2);
          reverse.run();
          await pending;
          assert(!checkbox.checked);
          assert.deepEqual(requests[2],['/api/search',body]);
          assert.match(controls.groupHint.children[0].children[0],/3 segments from 2 files/);
          resetSearch();
          renderResults({...lastResults,result:files});
          assert(!controls.groupHint); // Same title, three distinct documents.
          for(const context of [{related:{id:'a1'}},{media:'photo'},{action:'ask'}]){
            Object.assign(state,{media:null,related:null,action:'find'},context);
            await submit();
            assert(!controls.groupHint);
          }
          state.action='find';
          for(const mode of ['pages','attachments','moments']){
            $('mode').value=mode;
            await submit();
            assert(!controls.groupHint);
          }
        })().catch(e=>{console.error(e);process.exitCode=1});
        """,
        include_submit=True,
    )


def test_scoped_modes_send_only_their_own_explicit_parameters():
    run_ui(
        r"""
        const props={};
        const $=id=>props[id]??={value:'',focus:()=>{}};
        const t=(zh,en)=>en;
        const {quoteRequest,ticketRequest}=createScopedSearch({$,t:zh=>zh,notify:()=>{}});
        const scope={required_tags:['Model-X','v2'],collection:'manuals'};
        $('quoteChannel').value='subtitle';
        const q='怎么办？';
        assert.deepEqual(ticketRequest(q,scope),{...scope,question:q});
        $('ticketCode').value=' E17 ';
        $('ticketField').value=' 处理办法 ';
        $('ticketExpected').value=' 重试 ';
        updateTicketSummary();
        assert.equal($('ticketOverrides').textContent, ' · Code E17 · Field 处理办法 · Expected 重试');
        assert.deepEqual(ticketRequest(q,scope),
          {...scope,question:q,code:'E17',field:'处理办法',expected:'重试'});
        assert.deepEqual(quoteRequest('打开设置',scope),
          {...scope,phrase:'打开设置',channel:'subtitle',limit:10});
        $('quoteWords').checked=true;
        assert.deepEqual(quoteRequest('check the inlet',scope),
          {...scope,phrase:'check the inlet',channel:'subtitle',limit:10,match:'words'});
        assert.equal(ticketRequest(q,scope).match, undefined);
        $('ticketField').value='处理办法：';
        assert.equal(ticketRequest(q,scope),null);
        assert($('ticketOptions').open);
        assert.equal(ticketRequest('x'.repeat(1025),scope),null);
        for(const text of ['', 'a', '---', 'line\nbreak','x'.repeat(161)])
          assert.equal(quoteRequest(text,scope),null);
        assert.equal(quoteRequest('okay',null),null);
        """
    )


def test_quote_rules_switch_reset_and_validate_only_han_queries():
    run_ui(
        r"""
        const props = {};
        let warning, focused, english = false;
        const $ = id => props[id] ??= {focus(){focused=id}};
        const t = (zh,en) => english ? en : zh;
        const {resetQuotes,quoteControls,quoteRequest} =
          createScopedSearch({$,t,notify:msg=>warning=msg});
        const scope = {collection:'展览',required_tags:['海报']};
        const phrase = '打开设置';
        resetQuotes('subtitle');
        quoteControls(true);
        assert($('quoteLiteral').checked && !$('quoteHan').disabled);
        assert.deepEqual(quoteRequest(phrase,scope),{...scope,phrase,channel:'subtitle',limit:10});
        $('quoteLiteral').checked=false;
        $('quoteHan').checked=true;
        quoteControls(true);
        assert.match($('quoteHint').textContent,/连续汉字/);
        for (const text of [phrase,'打開設置','\u3400\u4dbf\u4e00\u9fff','水'.repeat(160)])
          assert.deepEqual(quoteRequest(text,scope),
            {...scope,phrase:text,channel:'subtitle',limit:10,match:'han'});
        for (const text of ['', '一二三','水'.repeat(161),'打开 设置','打开，设置','打開E17',
                            '打开设置\n','打开设置⭐','打开设置\u4dc0','打开设置\u{20000}']) {
          assert.equal(quoteRequest(text,scope),null);
          assert.equal(focused,'query');
          assert.match(warning,/原文匹配/);
        }
        english = true;
        quoteControls(true);
        assert.match($('quoteHint').textContent,/4–160/);
        assert.equal(quoteRequest('check the inlet',scope),null);
        assert.match(warning,/Literal/);
        quoteControls(false);
        assert($('quoteOptions').hidden && $('quoteHan').disabled && !$('quoteHan').checked);
        quoteControls(true);
        assert.equal($('quoteChannel').value,'any');
        assert($('quoteLiteral').checked);
        assert.equal(quoteRequest('打开，设置',scope).match,undefined);
        $('quoteWords').checked=true;
        quoteControls(true);
        assert.match($('quoteHint').textContent,/commas/);
        assert.equal(quoteRequest('check the inlet',scope).match,'words');
        resetQuotes('subtitle');
        assert.equal(quoteRequest(phrase,scope).match,undefined);
        """
    )


def test_quote_voice_is_optional_and_cleared_when_the_filter_is_hidden():
    run_ui(
        r"""
        const props = {}, scope = {collection:'研讨会',required_tags:['公开']};
        let warning, focused;
        const $ = id => props[id] ??= {value:'',focus(){focused=id}};
        const {quoteControls,quoteRequest,resetQuotes} =
          createScopedSearch({$,t:zh=>zh,notify:text=>warning=text});
        const voice = $('quoteVoice'), channel = $('quoteChannel');
        const request = () => quoteRequest('原话',scope);
        resetQuotes();
        quoteControls(true);
        assert(!voice.disabled && !$('quoteVoiceControl').hidden);
        voice.value = '   ';
        assert.deepEqual(request(),{...scope,channel:'any',phrase:'原话',limit:10});
        voice.value = '  Lin   CHEN  ';
        assert.equal(request().voice,'Lin CHEN');
        channel.value = 'subtitle';
        quoteControls(true);
        assert.deepEqual(request(),{...scope,channel:'subtitle',phrase:'原话',limit:10,voice:'Lin CHEN'});
        for (const name of ['王','𠀀'.repeat(80),'José Pérez','主持人 2']) {
          voice.value = name;
          assert.equal(request().voice,name);
        }
        for (const name of ['𠀀'.repeat(81),'A\tB','A\u00a0B','A\u2028B','A\u200bB','A\ud800B']) {
          voice.value = name;
          assert.equal(request(),null);
          assert.equal(focused,'quoteVoice');
          assert.match(warning,/80/);
        }
        channel.value = 'speech';
        assert.deepEqual(request(),{...scope,channel:'speech',phrase:'原话',limit:10});
        quoteControls(true);
        assert(voice.disabled && $('quoteVoiceControl').hidden && voice.value==='');
        channel.value = 'any';
        quoteControls(true);
        assert(!voice.disabled && !$('quoteVoiceControl').hidden && !('voice' in request()));
        voice.value = '讲解员';
        quoteControls(false);
        assert(voice.disabled && $('quoteVoiceControl').hidden && voice.value==='');
        quoteControls(true);
        voice.value = '旁白';
        resetQuotes('subtitle');
        assert(!('voice' in request()));
        """
    )


def test_han_submission_never_retries_as_a_different_search():
    run_ui(
        """
        const props={}, calls=[], messages=[];
        let searchJob, lastResults;
        const $=id=>props[id]??={value:'',focus(){},replaceChildren(){},classList:{add(){}}};
        const state={action:'find',scope:'讲座'};
        const t=zh=>zh, notify=text=>messages.push(text), home=()=>{}, resetSearch=()=>{};
        const scopedSearch=createScopedSearch({$,t,notify});
        const job=()=>new AbortController(), restricted=()=>false;
        const collArg=()=>({collection:state.scope});
        const scopedFilters=()=>({...collArg(),required_tags:['周三']});
        const window={scrollTo(){}},div=()=>{},small=notify,icon=()=>{},btn=()=>{},renderResults=()=>{};
        const api=async(path,request)=>{
          calls.push([path,request.method,request.json]);
          if (request.json.match) throw Object.assign(new Error(),{status:422});
          return {hits:[]};
        };
        $('mode').value='quotes';
        $('quoteChannel').value='speech';
        $('quoteHan').checked=true;
        (async()=>{
          $('query').value='打开 E17';
          await submit();
          assert.equal(calls.length,0);
          assert.match(messages.at(-1),/原文匹配/);
          $('query').value='打開設置';
          await submit();
          const body={...scopedFilters(),channel:'speech',phrase:'打開設置',limit:10};
          assert.deepEqual(calls,[['/api/search/quotes','POST',{...body,match:'han'}]]);
          assert.match(messages.at(-1),/原文匹配/);
          scopedSearch.resetQuotes('speech');
          await submit();
          assert.deepEqual(calls[1],['/api/search/quotes','POST',body]);
          assert.deepEqual(lastResults.quotes,body);
          scopedSearch.resetQuotes('any');
          $('quoteHan').checked=true;
          $('quoteVoice').value='讲解员';
          await submit();
          assert.equal(calls.length,3);
          assert.deepEqual(calls[2],['/api/search/quotes','POST',
            {...body,channel:'any',match:'han',voice:'讲解员'}]);
          assert.match(messages.at(-1),/说话人筛选/);
          assert.equal($('quoteVoice').value,'讲解员');
        })().catch(e=>{console.error(e);process.exitCode=1});
        """,
        include_submit=True,
    )


def test_quote_voice_belongs_to_the_matched_cue_and_stays_out_of_the_quote():
    run_ui(
        """
        let opened, english=false;
        const links=[], notes=[];
        const output={replaceChildren(){links.length=0},append(node){if(node?.run)links.push(node)}};
        const {quoteResults,matchingWindow,voiceBadge}=createScopedSearch({
          $:()=>output,t:(zh,en)=>english?en:zh,count:String,small:text=>notes.push(text),
          el:(tag,attrs,...children)=>({tag,attrs,children}),div:(css,...nodes)=>nodes,
          btn:(nodes,title,icon,run)=>({nodes,title,run}),details:record=>opened=record
        });
        const voice='Lin Chen', request={channel:'any',voice};
        const plain={evidence_id:'cue',document_id:'file',collection:'talks',title:'Session',
          modality:'text',version:1,channel:'subtitle',precision:'cue',quote:'原话',start:2,end:4};
        const first={...plain,voice}, second={...plain,voice:'lin Chen'};
        const speech={...plain,modality:'audio',precision:'word',channel:'speech'};
        const hits=[first,second,plain,speech,{...speech,voice},{...plain,voice:'A'.repeat(81)}];
        quoteResults(request,{hits});
        assert.equal(links.length,1);
        assert(links[0].title.includes('字幕标注 Lin Chen'));
        const badge=links[0].nodes.find(x=>x?.attrs?.class==='timed-voice');
        assert.equal(badge.children[1].tag,'bdi');
        assert.deepEqual(badge.children[1].children,[voice]);
        assert.deepEqual(links[0].nodes.find(x=>x?.tag==='p').children,['原话']);
        links[0].run();
        assert.equal(opened.voice,voice);
        const doc={...plain,id:'cue',is_current:true,text:'这句原话',meta:{kind:'subtitle',voice}};
        assert(matchingWindow(opened,doc));
        assert(!matchingWindow(opened,{...doc,meta:{kind:'subtitle',voice:second.voice}}));
        assert.equal(voiceBadge(undefined),null);
        english=true;
        quoteResults({channel:'any'},{hits});
        assert.equal(links.length,4);
        assert(links[1].title.includes('WebVTT label lin Chen'));
        for (const link of links.slice(2)) assert(!link.title.includes('WebVTT label'));
        quoteResults(request,{hits:[]});
        assert.match(notes.at(-1),/clear the speaker filter/);

        const video={...first,modality:'video',clipped:true};
        const cue={start:1,end:4,text:'这句原话',voice};
        const media={...doc,modality:'video',end:6,meta:{subtitles:[cue]}};
        assert(matchingWindow(video,media));
        media.meta.subtitles=[{...cue,voice:'Narrator'},{...cue,text:'另外一句'},{...cue,start:3}];
        assert(!matchingWindow(video,media));
        assert(matchingWindow({...video,voice:'Narrator'},media));
        """
    )


def test_han_results_keep_original_spelling_and_rule_when_opened():
    run_ui(
        """
        let opened, english = false;
        const t=(zh,en)=>english?en:zh;
        const links=[], labels=[], excerpts=[];
        const output={
          replaceChildren(){links.length=0},
          append(node){if(node?.run)links.push(node)}
        };
        const {quoteResults,quoteLabel,subtitleRanges}=createScopedSearch({
          $:()=>output,t,count:String,div:()=>{},small:text=>labels.push(text),
          el:(name,opts,text)=>{if(name==='p')excerpts.push(text)},
          btn:(content,title,icon,run)=>({title,run}), details:record=>opened=record
        });
        const request={channel:'subtitle',phrase:'打开设置',match:'han'};
        const hit={collection:'docs',document_id:'guide',title:'字幕',version:1,evidence_id:'cue',
          modality:'text',quote:'打開設置',precision:'cue',channel:'subtitle',start:4,end:6,
          normalized:true};
        const exact={...hit,quote:'打开设置',normalized:false};
        quoteResults(request,{hits:[hit,exact,{...hit,normalized:undefined},{...hit,normalized:1}]});
        assert.equal(links.length,2);
        assert.deepEqual(excerpts,['打開設置','打开设置']);
        assert.equal(labels.filter(text=>text.includes('简繁匹配')).length,1);
        assert(!labels.some(text=>text.includes('逗号')));
        assert.match(links[0].title,/简繁匹配.*打開設置/);
        assert(!links[1].title.includes('简繁'));
        links[1].run();
        assert(!quoteLabel(opened).includes('简繁'));
        links[0].run();
        assert.equal(opened.quote,'打開設置');
        assert.match(quoteLabel(opened),/简繁匹配/);
        const doc={...hit,id:'cue',meta:{kind:'subtitle'},is_current:true,text:'请打開設置。'};
        assert.deepEqual(subtitleRanges(opened,doc),[{start:1,end:5,quote:'打開設置'}]);
        english=true;
        assert.match(quoteLabel(opened),/Simplified/);
        assert(!quoteLabel(opened).includes('Comma'));
        assert.equal(hit.quoteMatch,undefined);
        quoteResults(request,{hits:[]});
        assert(labels.some(text=>text.includes('Literal')));
        """
    )


def test_timed_results_open_only_requested_sources_and_play_media_only():
    run_ui(
        """
        const calls=[];
        const links=[];
        const output={replaceChildren:()=>links.length=0, append:el=>{if(el?.run)links.push(el)}};
        const {quoteResults,quoteLabel}=createScopedSearch({
          $:()=>output,t:(zh,en)=>en,count:String,
          el:()=>{},div:()=>{},small:()=>{},
          btn:(content,title,icon,run)=>({title,run}),
          details:(...args)=>calls.push(args)
        });
        const source={collection:'manuals',document_id:'doc',title:'guide',version:1,
          evidence_id:'audio',modality:'audio',quote:'Try again',precision:'word',
          channel:'speech',start:2,end:3.025};
        const subtitle={...source, evidence_id:'srt',modality:'text',channel:'subtitle',precision:'cue'};
        const hits=[source,subtitle,{...source,collection:'elsewhere'},{...source,end:1}];
        quoteResults({collection:'manuals',channel:'speech'},{hits});
        assert.equal(links.length,1);
        assert(links[0].title.includes('Play from match · 00:02 – 00:03.025'));
        links[0].run();
        assert.deepEqual(calls.pop(),[{...source,id:'audio'},true,[],true]);
        quoteResults({collection:'manuals',channel:'any'},{hits,truncated:true});
        assert.equal(links.length,2);
        assert(links[1].title.includes('View subtitle'));
        links[1].run();
        assert.deepEqual(calls.pop(),[{...subtitle,id:'srt'},true,[],false]);
        const pause={...subtitle,normalized:true,quote:'try, again'};
        const exact={...source,normalized:false};
        quoteResults({collection:'manuals',channel:'any',match:'words'},{hits:[source,pause,exact]});
        assert.equal(links.length,2);
        links[1].run();
        assert(!quoteLabel(calls.pop()[0]).includes('Comma'));
        links[0].run();
        const record=calls.pop()[0];
        assert.equal(record.quote,'try, again');
        assert(quoteLabel(record).includes('Comma in source'));
        quoteResults({collection:'manuals',channel:'any'},{hits:[pause,source]});
        assert.equal(links.length,1);
        """
    )


def test_ticket_revision_and_same_row_header_are_traceable_in_the_original():
    run_ui(
        r"""
        const sourceTools=createSourceTools({});
        let locale='en';
        const t=(zh,en)=>locale==='en'?en:zh;
        const where=()=> 'p.1';
        const el=(tag,attrs,text)=>text,div=(name,...items)=>items.filter(Boolean).join('|');
        const small=s=>s, btn=(text,title,icon,run)=>({text,run});
        let opened;
        const details=(...args)=>opened=args;
        const quad=(x,y)=>[[x,y],[x+.1,y],[x+.1,y+.1],[x,y+.1]];
        const doc={id:'e',modality:'pdf',page:1,document_id:'d',version:2,collection:'manuals',
                   text:'📘 Remedy\nE17 Reset Model-X v2\nE18 Reset'};
        const scope={model:{value:'Model-X',quote:'Model-X',quote_start:19,quote_end:26},
                     version:{value:'v2',quote:'v2',quote_start:27,quote_end:29}};
        const table={header:{quote:'Remedy',quote_start:2,quote_end:8,quad:quad(.6,.1)},
                     code_quad:quad(.2,.4),value_quad:quad(.6,.4),scope};
        const hit={...doc,evidence_id:'e',value:'Reset',quote:'Reset',quote_start:13,quote_end:18,
                   code:'E17',code_start:9,code_end:12,table,created_at:'2026-06-01T03:14:00+00:00'};
        const link=lookupSource(hit);
        assert(link.text.includes('same row · Header “Remedy”'));
        assert.equal(lookupSource(hit,'E17 · Reset').text.split('Reset').length,2);
        assert(link.text.includes('Revision added '+new Date(hit.created_at).toLocaleString(locale)));
        assert(link.text.includes('Check the source for its effective date'));
        link.run();
        const [record,show,ranges]=opened;
        assert(show);
        assert.deepEqual(ranges, [{start:2,end:8,quote:'Remedy'}, {start:9,end:12,quote:'E17'},
           {start:13,end:18,quote:'Reset'}, {start:19,end:26,quote:'Model-X'},
           {start:27,end:29,quote:'v2'}]);
        assert.deepEqual(sourceTools.sourceRanges(record,doc,ranges),ranges);
        assert.deepEqual(sourceTools.tableCells(record,doc,ranges),[]);
        const model=quad(.1,.4),version=quad(.8,.4);
        const complete={...hit,scope:{model:{...scope.model,quad:model},
                                      version:{...scope.version,quad:version}}};
        const cells=sourceTools.tableCells(complete,doc,ranges);
        assert.deepEqual(cells,[table.header.quad,table.code_quad,table.value_quad,model,version]);
        for(const edit of [{page:2},{evidence_id:'other'},{document_id:'other'},{version:3},
                           {code_start:0},{quote:'wrong'},{table:{...table,value_quad:null}}])
          assert.deepEqual(sourceTools.tableCells({...complete,...edit},doc,ranges),[]);
        assert.deepEqual(sourceTools.tableCells(complete,doc,ranges.slice(1)),[]);
        const changed={...doc,text:doc.text.replace('Remedy','Status')};
        assert.deepEqual(sourceTools.sourceRanges(record,changed,ranges),[]);
        openLookupSource({...hit,modality:'text',table:null,scope});
        assert.deepEqual(opened[2],ranges.slice(1));
        openLookupSource({...hit,modality:'text',table:null,scope,quote:'Reset Model-X v2',quote_end:29});
        assert.equal(opened[2].length,2);
        locale='zh-CN';
        assert(lookupSource(hit).text.includes('同一行 · 表头「Remedy」'));
        assert(lookupSource(hit).text.includes('修订入库时间'));
        assert(!lookupSource({...hit,created_at:'bad'}).text.includes('修订入库时间'));
        for (const edit of [{header:null},{value_quad:null},{code_quad:quad(1,.1)},
                            {header:{...table.header,quote_end:9}}]) {
          const invalid=lookupSource({...hit,table:{...table,...edit}});
          assert(!invalid.text.includes('同一行'));
          invalid.run();
          assert.deepEqual(opened[2],ranges.slice(1));
        }
        """
    )


def test_real_ticket_and_subtitle_agree_with_the_browser(tmp_path, monkeypatch):
    from omnimind.core import KnowledgeBase
    from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
    from omnimind.ticket import TicketRequest, resolve_ticket
    from omnimind.types import Principal

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    editor = Principal("helpdesk", frozenset({"manuals"}), True)
    filters = {"collection": "manuals", "required_tags": ["Model-X", "v2"]}
    params = dict(question="E17 如何处理？", expected="重试", **filters)
    request = TicketRequest(**params)
    with closing(KnowledgeBase(tmp_path / "library")) as kb:

        def publish(name, text):
            path = tmp_path / name
            path.write_text(text, encoding="utf8")
            kb.ingest(editor, path, "manuals", tags=filters["required_tags"])

        publish("manual.txt", "故障码: E17\n处理办法: 重试\n故障码: E18\n处理办法: 取消")
        found = resolve_ticket(kb, editor, request)
        publish("second.txt", "故障码: E17\n处理办法: 复位")
        conflict = resolve_ticket(kb, editor, request)
        publish("talk.srt", "1\n00:00:01,025 --> 00:00:04,999\n📘 重试按钮\ncheck, the inlet")
        [hit] = locate_quotes(kb, editor, MomentQuoteRequest(phrase="重试", **filters))["hits"]
        words = MomentQuoteRequest(phrase="check the inlet", match="words", **filters)
        [pause] = locate_quotes(kb, editor, words)["hits"]
        doc = kb.evidence(editor, hit["evidence_id"])

    assert found["status"] == "matched" and conflict["status"] == "conflict"
    run_ui(
        r"""
        const {params,found,conflict,hit,doc,pause} = payload;
        const {validTicket,matchingWindow,timeString,timeRange,subtitleRanges} =
          createScopedSearch({reviewMatchesSelection});
        assert(validTicket(params,found));
        assert(validTicket(params,conflict));
        for(const edit of [{code:'E18'},{answer:'复位'},{required_tags:['v2']},{status:'mismatch'}])
          assert(!validTicket(params,{...found,...edit}));
        assert(!validTicket(params,{...conflict,answer:'重试'}));
        assert(matchingWindow(hit,doc));
        assert(matchingWindow(pause,doc));
        assert(pause.normalized);
        assert.equal(subtitleRanges(pause,doc)[0].quote,'check, the inlet');
        assert.equal(timeRange(hit),'00:01.025 – 00:04.999');
        assert.equal(timeString(4.8,true),'00:04.8');
        assert.equal(timeString(4.25,true),'00:04.25');
        assert.equal(timeString(60.002,true),'01:00.002');
        assert.equal(timeString(3599.9999,true),'01:00:00');
        assert.equal(timeString(4.8),'00:04.800');
        const [span]=subtitleRanges(hit,doc);
        assert.equal(Array.from(doc.text).slice(span.start,span.end).join(''),'重试');
        assert.deepEqual(subtitleRanges(hit,{...doc,text:'重试重试'}),[]);
        const audio={...hit,modality:'audio',channel:'speech',precision:'word',start:1.32,end:1.42};
        const clip={...doc,modality:'audio'};
        assert(matchingWindow(audio,clip));
        for(const edit of [{end:0},{start:1},{end:5},{precision:'cue'},{document_id:'x'},{version:2}])
          assert(!matchingWindow({...audio,...edit},clip));
        assert(!matchingWindow(audio,{...clip,is_current:false}));
        """,
        params=params,
        found=found,
        conflict=conflict,
        hit=hit,
        pause=pause,
        doc=doc,
    )


def test_policy_example_and_explicit_inputs_in_each_language():
    from omnimind.policy_fields import parse_policy

    assets = Assets()
    assets.feed((STATIC / "index.html").read_text(encoding="utf8"))
    assert assets.attrs["policy"]["value"] == "policy"
    assert {"hidden", "disabled"} <= assets.attrs["policyFields"].keys()
    for name in ("policyCode", "policyDepartment", "policyOn", "policyField"):
        assert "required" in assets.attrs[name] and "value" not in assets.attrs[name]
    assert assets.attrs["policyOn"]["type"] == "date"
    for text, department, field, value in (
        (assets.sample, "研发部", "住宿上限", "500 元"),
        (assets.attrs["policySample"]["data-en"], "Engineering", "Lodging limit", "CNY 500"),
    ):
        query = dict(code="TR-7", department=department, field=field)
        [row] = parse_policy(text, on=date(2026, 10, 31), **query).applicable
        assert row["value"] == value
        assert parse_policy(text, on=date(2026, 11, 1), **query).applicable == []


def test_policy_submission_uses_only_explicit_inputs_and_never_calls_a_model():
    run_ui(
        """
        const props = {};
        let focused, searchJob, lastResults;
        const $=id=>props[id]??={value:'',focus:()=>focused=id,
                                 replaceChildren(){},classList:{add(){}}};
        const state={action:'find',scope:'travel'};
        const calls=[];
        const t=zh=>zh, notify=()=>{}, home=()=>{}, resetSearch=()=>{};
        const scopedSearch=createScopedSearch({$,t,notify});
        const job=()=>new AbortController(), restricted=()=>false;
        const collArg=()=>({collection:state.scope});
        const window={scrollTo(){}},div=()=>{},small=()=>{},icon=()=>{},renderResults=()=>{};
        const api=async(path,request)=>calls.push([path,request.method,request.json]);
        $('mode').value='policy';
        $('query').value='根据 TR-7 研发部 2026-10-08 估算住宿上限';
        $('ticketCode').value='E17';
        $('lookupTags').value='old';
        const scope={code:'TR-7',department:'研发部',on:'2026-10-08',field:'住宿上限'};
        (async()=>{
          for(const [key,value] of Object.entries(scope)) {
            await submit();
            const id='policy'+key[0].toUpperCase()+key.slice(1);
            assert.equal(focused,id);
            $(id).value=value;
          }
          for(const bad of ['2026-10-32','2026-2-01','2025-02-29','0000-01-01']) {
            $('policyOn').value=bad;
            await submit();
            assert.equal(focused,'policyOn');
          }
          $('policyOn').value=scope.on;
          $('policyCode').value='TR--7';
          await submit();
          assert.equal(focused,'policyCode');
          $('policyCode').value=scope.code;
          assert(!calls.length);
          assert.deepEqual(scopedSearch.policyRequest({required_tags:['old']}),scope);
          $('query').value='';
          await submit();
          const expected={...scope,collection:'travel'};
          assert.deepEqual(calls,[['/api/policy','POST',expected]]);
          assert.deepEqual(lastResults.policy,expected);
          assert(scopedResults());
          assert(!taggedMode());
        })().catch(e=>{console.error(e);process.exitCode=1});
        """,
        include_submit=True,
    )


def test_exact_policy_sources_and_conflicting_or_partial_records():
    from omnimind.policy_fields import parse_policy

    text = (
        "制度编号：TR-7\r\n适用部门: 研发部\r\n字段.备注: 🧳\n生效日期: 2026-10-01\n"
        "有效期至: 2026-10-08\n字段.住宿上限: 500 元"
    )
    query = dict(code="tr-7", department="研发部", field="住宿上限")
    on = date(2026, 10, 8)
    [record] = parse_policy(text, on=on, **query).applicable
    exclusive = text.replace("有效期至: 2026-10-08", "失效日期: 2026-10-09").replace(
        "500 元", "450 元"
    )
    [other] = parse_policy(exclusive, on=on, **query).applicable
    [ongoing] = parse_policy(text.replace("2026-10-08", "长期有效"), on=on, **query).applicable
    assert parse_policy(exclusive, on=date(2026, 10, 9), **query).applicable == []
    run_ui(
        r"""
        const {query,text,record,other}=payload;
        const sourceTools=createSourceTools({});
        let locale='zh-CN', panel, opened;
        const t=(zh,en)=>locale==='en'?en:zh;
        const $=()=>({replaceChildren:value=>panel=value});
        const div=(css,...parts)=>({css,parts,append(...items){this.parts.push(...items)}});
        const small=s=>s,el=(tag,attrs,text)=>({css:attrs.class,text});
        const where=()=>'',btn=(group,title,icon,run)=>({group,run});
        const details=(...args)=>opened=args;
        const {policyResults}=createScopedSearch({$,div,small,el,t,lookupSource});
        const doc={id:'e',document_id:'d',title:'Travel',collection:'travel',modality:'text',
                   version:2,created_at:'2026-12-31T07:00:00+00:00'};
        const hit={...doc,evidence_id:'e',...record};
        const response={...query,answer:record.value,status:'consistent',
                        reason:'consistent',citations:[hit]};
        const answers=()=>panel.parts.filter(item=>item.css==='ticket-answer').map(item=>item.text);
        const links=()=>panel.parts.filter(item=>item.run);
        const render=(edits={})=>policyResults(query,{...response,...edits});
        render();
        assert.deepEqual(answers(),['500 元']);
        assert(JSON.stringify(panel).includes('业务日期 2026-10-08'));
        assert(JSON.stringify(panel).includes('有效期至 2026-10-08（含当天）'));
        assert(JSON.stringify(panel).includes('修订入库时间'));
        links()[0].run();
        const [item,visible,ranges]=opened;
        assert(visible);
        assert.deepEqual(sourceTools.sourceRanges(item,{...doc,text},ranges),ranges);
        assert.deepEqual(ranges.map(r=>r.quote),text.split(/\r?\n/).filter(row=>!row.startsWith('字段.备注')));
        for(const edit of [{on:'2026-10-09'},{answer:'450 元'},{reason:'conflict'},
                           {citations:[{...hit,collection:'other'}]}]){
           render(edit);
           assert(!answers().length && !links().length);
        }
        locale='en';
        render({citations:[{...hit,...payload.ongoing}]});
        assert(JSON.stringify(panel).includes('Open-ended'));
        render({status:'conflict',reason:'conflict',citations:[hit,{...hit,...other}]});
        assert(!answers().length && links().length===2);
        assert(JSON.stringify(panel).includes('Expires on 2026-10-09 (exclusive)'));
        render({status:'insufficient',reason:'ambiguous',citations:[hit,hit]});
        assert(!answers().length && links().length===2);
        const candidate={...doc,evidence_id:'e',match_source:'native',
                         code:'TR-7',code_start:5,code_end:9,quote:text};
        render({status:'insufficient',reason:'not_applicable',citations:[],candidates:[candidate]});
        assert(!answers().length && links().length===1);
        assert(!JSON.stringify(panel).includes('500 元'));
        links()[0].run();
        assert.deepEqual(opened[2],[{start:5,end:9,quote:'TR-7'}]);
        """,
        query={**query, "on": on.isoformat(), "collection": "travel"},
        record=record,
        other=other,
        ongoing=ongoing,
        text=text,
    )
