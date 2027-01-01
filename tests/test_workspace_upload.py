"""Exercise collection changes and the real workspace upload handler without a server."""

import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).parents[1] / "src" / "omnimind" / "static" / "app.js"


def run_ui(script):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for workspace checks")
    app = APP.read_text(encoding="utf8")
    code = [app[app.index("const allowedCollections =") : app.index("const inTour =")]]
    for name in ("switchCollection", "clearChat", "uploadData", "upload"):
        start = app.index("function " + name + "(")
        code.append(app[start : app.index("\n}", start) + 2])
    code.append(
        """
        const assert = require('node:assert/strict'), FormData = Map;
        const state = {status:{write:true}, scope:'', collections:[{name:'Public'}], view:'chat'};
        const chat = {turns:[], sources:[]};
        const calls = [], responses = [], notices = [];
        const modal = {close(){this.open=false}, querySelectorAll(){return []}};
        const nodes = {modal, chatQuery:{value:'',focus(){}}, chatLog:{replaceChildren(){}}, drawer:{}};
        const $ = id => nodes[id];
        const t = (cn,en) => en, size = String, icon = String, small = String, fileCount = String;
        const label = (title,field) => field, errorText = err => err.message;
        const noop = () => {}, window = {scrollTo:noop}, notify = text => notices.push(text);
        const navOpen = noop, clearFileFilters = noop, clearReview = noop, closeHistory = noop;
        const droppable = noop, renderChat = noop, navigation = noop, renderFiles = noop;
        const refresh = async () => {};
        function el(tag, props, ...children) {
          const element = {
            value:'', checked:false, children, ...props,
            append(...args){this.children.push(...args)}, replaceChildren(...args){this.children=args},
            focus(){}, setAttribute(key,value){this[key]=value},
            get options(){return this.children},
          };
          if(tag==='select') for(const child of children)
            child.remove=()=>element.children.splice(element.children.indexOf(child),1);
          if(props.id) nodes[props.id]=element;
          return element;
        }
        const div = (css,...items) => el('div',{class:css},...items);
        const btn = (text,title,symbol,onclick) => ({text,onclick,append(){}});
        function showModal(title,body){Object.assign(modal,{title,body,open:true})}
        const submitUpload = () => modal.body.onsubmit({preventDefault(){}});
        const files = ['a','b','c'].map(name=>({name}));
        async function api(path, {method,body}) {
          const {file,...fields}=Object.fromEntries(body);
          calls.push({path,method,name:file.name,...fields});
          const status = responses.shift();
          if(status!==200) throw Object.assign(new Error('Upload failed'),{status});
          if(!state.collections.some(c=>c.name===fields.collection))
            state.collections.push({name:fields.collection});
        }
        (async () => {
        """
    )
    code.extend([script, "})().catch(err=>{console.error(err);process.exitCode=1});"])
    subprocess.run([node, "-"], input="\n".join(code), encoding="utf8", check=True, timeout=10)


def test_create_checks_each_file_until_success_and_rechecks_after_rename():
    run_ui(
        """
        upload(files, true);
        const target=$('uploadCollection');
        assert.equal(target.list,undefined);
        target.value=' Public ';
        await submitUpload();
        assert.match($('uploadWarning').textContent,/already exists/);
        assert.equal(calls.length,0);
        target.value='Race';
        responses.push(409);
        await submitUpload();
        assert.equal(calls.length,1);
        assert.equal(calls[0].if_collection_empty,'true');
        assert.equal(state.scope,'');
        assert(modal.open);
        await submitUpload();
        assert.equal(calls.length,1);

        target.value='First';
        responses.push(500,200,409);
        await submitUpload();
        assert.deepEqual(calls.slice(1).map(c=>[c.name,c.if_collection_empty]),
                         [['a','true'],['b','true'],['c',undefined]]);
        assert.match($('uploadWarning').textContent,/latest version/);
        assert.equal(state.scope,'First');
        responses.push(500,200);
        await submitUpload();
        assert.deepEqual(calls.slice(4).map(c=>[c.name,c.if_collection_empty]),
                         [['a',undefined],['c',undefined]]);
        target.value='Second';
        responses.push(200);
        await submitUpload();
        assert.equal(calls.length,7);
        assert.deepEqual(calls.at(-1),{path:'/api/documents',method:'POST',name:'a',
          collection:'Second',if_collection_empty:'true',keep_title:'true',keep_tags:'true'});
        assert(!modal.open);
        """
    )


def test_duplicate_names_warn_about_revisions_in_one_queue():
    run_ui(
        """
        upload([{name:'manual.txt'},{name:' manual.txt '}],true);
        assert.equal($('uploadRepeated').hidden,false);
        upload(files,true);
        assert.equal($('uploadRepeated').hidden,true);
        """
    )


def test_creation_offers_only_unused_grants_and_never_redirects_on_conflict():
    run_ui(
        """
        state.status.allowed_collections=['Public','First','Second'];
        state.scope='Public';
        upload(files.slice(0,1),true);
        const target=$('uploadCollection');
        assert.deepEqual(target.options.map(o=>o.value),['','First','Second']);
        target.value='First';
        responses.push(409);
        await submitUpload();
        assert.equal(target.value,'');
        assert.deepEqual(target.options.map(o=>o.value),['','Second']);
        assert.equal(calls.length,1);
        assert.equal(state.scope,'Public');
        state.collections.push({name:'First'});
        target.value='Second';
        responses.push(200);
        await submitUpload();
        assert.equal(calls[1].if_collection_empty,'true');
        assert.deepEqual(newCollections(),[]);
        upload(files,true);
        assert(!modal.open);
        upload(files);
        assert.deepEqual($('uploadCollection').options.map(o=>o.value),['','Public','First','Second']);
        """
    )


def test_upload_metadata_options_and_chat_survive_retries_in_another_collection():
    run_ui(
        """
        chat.turns.push({query:'Earlier'});
        chat.sources.push({id:'evidence'});
        upload(files);
        const tags=$('uploadTags'), clear=$('clearUploadTags');
        assert.equal($('uploadCollection').value,'Public');
        tags.value=' ,， ';
        responses.push(200,409,500);
        await submitUpload();
        for(const call of calls){
          assert.equal(call.keep_title,'true');
          assert.equal(call.keep_tags,'true');
          assert(!('tags' in call || 'if_collection_empty' in call));
        }
        tags.value=' 北区，手册、 v2 ';
        responses.push(200,500);
        await submitUpload();
        assert.equal(calls[3].tags,'北区,手册,v2');
        assert(!('keep_tags' in calls[3]));
        clear.checked=true;
        clear.onchange();
        assert(tags.disabled);
        responses.push(200);
        await submitUpload();
        assert.deepEqual(calls.at(-1),{path:'/api/documents',method:'POST',name:'c',
          collection:'Public',keep_title:'true',tags:''});
        assert(!modal.open);
        assert.equal(state.scope,'');
        assert.equal(chat.turns[0].query,'Earlier');
        assert.equal(chat.sources[0].id,'evidence');
        assert.match(notices.at(-1),/Chat scope unchanged/);
        """
    )


def test_draft_alone_keeps_scope_and_switch_requires_confirmation_even_outside_chat():
    run_ui(
        """
        $('chatQuery').value='Unsent';
        state.view='library';
        upload(files.slice(0,1));
        responses.push(200);
        await submitUpload();
        assert.equal(state.scope,'');
        switchCollection('');
        assert(!modal.open);
        switchCollection('Public');
        assert(modal.open);
        assert.equal(state.scope,'');
        modal.body.children.at(-1).children[0].onclick();
        assert.equal($('chatQuery').value,'Unsent');
        assert.equal(state.scope,'');
        chat.turns.push({query:'Earlier'});
        chat.sources.push({id:'private'});
        const task = chat.task = new AbortController();
        switchCollection('Public');
        modal.body.children.at(-1).children[1].onclick();
        assert(task.signal.aborted);
        assert.equal(state.scope,'Public');
        assert(!hasChat() && !modal.open);
        switchCollection('');
        assert(!modal.open);
        assert.equal(state.scope,'');
        """
    )
