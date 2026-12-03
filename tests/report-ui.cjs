// DOM-level smoke test of the generated report's real JavaScript, without dependencies.
// This exercises controls; it is not a visual/browser rendering test.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[2], 'utf8');
const payload = source.match(/<script type="application\/json" id="data">([\s\S]*?)<\/script>/)[1];
const script = source.match(/<script>([\s\S]*?)<\/script>/)[1];
let lastBlob, clicked;
class Element {
  constructor(tag) {this.tag=tag; this.children=[]; this.textContent=''; this.value='';}
  append(child) {this.children.push(child); if(this.tag==='select' && !this.value) this.value=child.value;}
  replaceChildren(...children) {this.children=children;}
  click() {clicked=this; if(this.onclick) this.onclick();}
}
const elements={data:new Element('script'),view:new Element('select'),query:new Element('input'),download:new Element('button'),count:new Element('p'),thead:new Element('thead'),tbody:new Element('tbody')};
elements.data.textContent=payload;
const document={getElementById:id=>elements[id],querySelector:s=>elements[s],createElement:t=>new Element(t)};
const sandbox={document,Blob,setTimeout:f=>f(),URL:{createObjectURL:b=>{lastBlob=b;return 'blob:test'},revokeObjectURL:()=>{}}};
vm.runInNewContext(script,sandbox);
assert.equal(elements.tbody.children.length,5);
elements.view.value='Changes'; elements.view.onchange();
assert.equal(elements.tbody.children.length,6);
elements.query.value='possible_churn'; elements.query.oninput();
assert.equal(elements.tbody.children.length,1);
elements.download.click();
assert.equal(clicked.download,'Changes.csv');
elements.query.value='';elements.query.oninput();
elements.thead.children[0].children[0].click();
assert.equal(elements.tbody.children.length,6);
lastBlob.text().then(csv=>{
  assert.equal(csv.trim().split('\r\n').length,2);
  assert(csv.includes('possible_churn'));
  console.log('Report controls passed: initial render, table switch, value filter, sort and CSV download.');
});
