"""Source coordinates and revision comparisons in the browser's real helpers."""

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[1] / "src" / "omnimind" / "static"


def run_node(script: str) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for workspace checks")
    source = (STATIC / "source-tools.js").read_text(encoding="utf8")
    subprocess.run(
        [node, "-"],
        check=True,
        input=source + "\nconst assert=require('node:assert/strict');\n" + script,
        encoding="utf8",
        timeout=10,
    )


def test_copy_citation_accepts_one_complete_line_or_a_bare_id():
    run_node(
        r"""
        const {citationId} = createSourceTools({});
        const id = 'f7ab90cd'.repeat(4);
        assert.equal(citationId('  ' + id.toUpperCase() + '\n'), id);
        const line = '手册 · 指南 · 第 2 页 · 客服 · v17 · ' + id;
        assert.equal(citationId(line), id);
        assert.equal(citationId('Poster.png · Gallery · v1 · ' + id), id);
        assert.equal(citationId('Clip · 0:01 – 0:04 · Media · v2 · ' + id), id);
        for (const bad of ['', ' ', id.slice(1), id + '0', 'z'.repeat(32), '/api/evidence/' + id,
                           'Title · ' + id, line + '?query', line + '\n' + line, id + '\n' + id])
          assert.equal(citationId(bad), null);
        """
    )


def test_saved_citation_checks_exact_ids_and_only_tries_files_on_not_found():
    run_node(
        r"""
        const id = 'a'.repeat(32), file = 'b'.repeat(32);
        const saved = {id, document_id:file, is_current:false, version:1};
        const paths = [];
        const job = new AbortController();
        const answers = [saved, 404, {id:file, version:2}, 401, 403, 429, 500, {id:file}, 404];
        const api = async (path, {signal}) => {
          assert.equal(signal, job.signal);
          paths.push(path);
          const item = answers.shift();
          if (typeof item === 'number') throw Object.assign(new Error(), {status:item});
          return item;
        };
        const {resolveCitation} = createSourceTools({api, t:(_,en)=>en, enc:encodeURIComponent});
        (async () => {
          assert.equal(await resolveCitation(id, job.signal), saved);
          assert.deepEqual(await resolveCitation(file, job.signal), {id:file, version:2});
          assert.deepEqual(paths, ['/api/evidence/'+id, '/api/evidence/'+file, '/api/documents/'+file]);
          for (const status of [401,403,429,500])
            await assert.rejects(resolveCitation(id, job.signal), {status});
          await assert.rejects(resolveCitation(id, job.signal), /does not match/);
          const late = resolveCitation(file, job.signal);
          job.abort();
          await assert.rejects(late, {status:404});
          assert.equal(paths.length, 9);
          assert.equal(paths.filter(path => path.includes('/documents/')).length, 1);
        })().catch(err => {console.error(err); process.exitCode=1;});
        """
    )


def test_exact_unicode_offsets_and_region_identity():
    run_node(
        r"""
        const {sourceRanges, checkedRegions} = createSourceTools({});
        const doc = {id:'e', document_id:'d', collection:'c', text:'⭐📘E17\n复位 E17',
                     is_current:false, version:2, page:4};
        const req = {start:2, end:8, quote:'E17\n复位'};
        assert.deepEqual(sourceRanges(doc,doc,[{start:2,end:8}]),[req]);
        for (const edit of [{id:'other'},{collection:'new'},{document_id:'d2'},{version:1}])
          assert.deepEqual(sourceRanges({...doc,...edit},doc,[req]),[]);
        for(const edit of [{start:3},{end:7},{quote:'E18'},{start:-1},{end:400}])
          assert.deepEqual(sourceRanges(doc,doc,[{...req,...edit}]),[]);
        assert.deepEqual(sourceRanges(doc,doc,[req,req]),[]);
        const quad = [[0,.2],[.9,.2],[.9,.25],[0,.25]];
        const box = {source:'native',quote_start:2,quote_end:5,quote:'E17',quad};
        const result = {status:'located',evidence_id:'e',document_id:'d',version:2,page:4,
                        is_current:false,regions:[box,{...box,quote_start:6,quote_end:8,quote:'复位'}]};
        const read = row => checkedRegions(doc,req,{...result,...row});
        assert.deepEqual(read({}).regions,result.regions);
        assert.equal(read({regions:[{...box,source:'ocr'}]}).status,'located');
        for (const edit of [{version:1},{evidence_id:'e2'},{document_id:'d2'},{page:5},{is_current:true}])
          assert.equal(read(edit).status,'changed');
        for (const edit of [{quote_start:9,quote_end:12},{quote:'E18'},{source:'derived'},
                            {quad:quad.slice(1)},{quad:[[0,NaN],...quad.slice(1)]},
                            {quad:[[0,2],...quad.slice(1)]},{quad:quad.slice().reverse()}])
          assert.equal(read({regions:[box,{...box,...edit}]}).status,'unavailable');
        assert.equal(read({status:'ambiguous',regions:[]}).status,'ambiguous');
        assert.equal(read({regions:[]}).status,'unavailable');
        """
    )


def test_switching_highlights_and_closing_drawer_cancel_old_regions():
    run_node(
        r"""
        const byTag = {};
        function el(tag, props={}, ...kids) {
          const node = {tag,kids,textContent:'',...props,
                        append(n){kids.push(n)}, replaceChildren(){kids.length=0},
                        setAttribute(k,v){this[k]=v}};
          byTag[tag] = node;
          return node;
        }
        const calls=[];
        const api=(path,args)=>new Promise(resolve=>calls.push({path,...args,resolve}));
        const div=(style,...children)=>el('div',{className:style},...children);
        const t=(zh,en)=>en;
        globalThis.document={createElementNS:(ns,tag)=>el(tag)};
        const {regionPreview}=createSourceTools({api,t,el,div,enc:encodeURIComponent,
                                                 loadPreview:async()=>{}});
        const job = new AbortController();
        const doc={id:'e',document_id:'d',is_current:true,version:1,page:null};
        const ranges=[{start:0,end:3,quote:'E17'},{start:8,end:10,quote:'复位'},
                      {start:11,end:525,quote:'a'.repeat(514)}];
        const response = i=>({status:'located',evidence_id:'e',document_id:'d',is_current:true,
          version:1,page:null,regions:[{source:'ocr',quote_start:ranges[i].start,quote_end:ranges[i].end,
          quote:ranges[i].quote,quad:[[0,0],[.8,0],[.8,.1],[0,.1]]}]});
        (async()=>{
          const {select}=regionPreview(doc,ranges,job);
          const first=select(0), second=select(1);
          assert.equal(calls[1].path,'/api/evidence/e/regions');
          assert.equal(calls[1].method,'POST');
          assert.deepEqual(calls[1].json,{quote:'复位',quote_start:8,quote_end:10});
          assert(calls[0].signal.aborted);
          calls[1].resolve(response(1));
          await second;
          assert.equal(byTag.svg.kids.length,1);
          assert.equal(byTag.polygon.points,'0,0 800,0 800,100 0,100');
          assert.match(byTag.span.textContent,/OCR/);
          calls[0].resolve({status:'unavailable'});
          await first;
          assert.equal(byTag.svg.kids.length,1);
          await select(2);
          assert.equal(calls.length,2);
          assert.equal(byTag.svg.kids.length,0);
          const third=select(0);
          job.abort();
          assert(calls[2].signal.aborted);
          calls[2].resolve(response(0));
          await third;
          assert.equal(byTag.svg.kids.length,0);
        })().catch(e=>{console.error(e);process.exitCode=1});
        """
    )


def test_version_controls_compare_only_same_source_in_reading_order():
    run_node(
        """
        const {revisionOrder, difference} = createSourceTools({});
        const a={id:'a',version:1,source:'manual',collection:'public'};
        const b={...a,id:'b',version:2};
        const c={...b,id:'c',version:3};
        const versions=[c,b,a];
        assert.deepEqual(revisionOrder(c,versions),[b,c]);
        assert.deepEqual(revisionOrder(b,versions,'a'),[a,b]);
        assert.deepEqual(revisionOrder(a,versions,'c'),[a,c]);
        assert.deepEqual(revisionOrder(a,versions,'a'),[]);
        assert.deepEqual(revisionOrder(c,[c,{...a,source:'other'}]),[]);
        assert.deepEqual(revisionOrder(c,[c,{...a,collection:'private'}]),[]);
        const pairs = [['防水🔵检查','防水🟡检查'],['ab','aaab'],['','e17'],['aaa','a'],['a','a']];
        for (const [x,y] of pairs) {
          const [left,right]=difference(x,y);
          assert.equal(left.join(''),x);
          assert.equal(right.join(''),y);
          assert.equal(left[0],right[0]);
          assert.equal(left[2],right[2]);
        }
        assert.deepEqual(difference(...pairs[0]),[['防水','🔵','检查'],['防水','🟡','检查']]);
        """
    )
