"""Check the workbench's scoped requests and responses without any model calls."""

from __future__ import annotations

import json
import shutil
import subprocess
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[1] / "src" / "omnimind" / "static"


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.scripts = []
        self.styles = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if "id" in data:
            assert data["id"] not in self.ids
            self.ids.add(data["id"])
        if tag == "script":
            assert "defer" in data
            self.scripts.append(data["src"])
        if tag == "link" and data.get("rel") == "stylesheet":
            self.styles.append(data["href"])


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
        "lookupTags",
    } <= assets.ids


def run_ui(js, **payload):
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
        assert(quoteLabel(pause).includes('Comma in source'));
        assert(!quoteLabel(exact).includes('Comma'));
        links[0].run();
        assert.equal(calls.pop()[0].quote,'try, again');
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
        const {validTicket,matchingWindow,timeRange,subtitleRanges} =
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
