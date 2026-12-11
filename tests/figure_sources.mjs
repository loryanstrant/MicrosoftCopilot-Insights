// Read-only TypeScript AST audit. No compiler dependency beyond the installed tsc.
import ts from '../frontend/node_modules/typescript/lib/typescript.js';
import fs from 'node:fs';
import path from 'node:path';
const root = path.resolve('frontend/src');
const fields = {KpiCard:['label','value'], Gauge:['label','value'], Stat:['label','value'], Donut:['centreLabel','centre']};
function figures(text,file) {
 const ast=ts.createSourceFile(file,text,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX),out=[];
 function visit(n) {
  if(ts.isJsxOpeningElement(n)||ts.isJsxSelfClosingElement(n)) {
   const pair=fields[n.tagName.getText(ast)];
   if(pair){const attrs=Object.fromEntries(n.attributes.properties.filter(ts.isJsxAttribute).map(a=>[a.name.getText(ast),a.initializer]));
    const label=attrs[pair[0]],value=attrs[pair[1]];
    const labelValue=label&&ts.isJsxExpression(label)?label.expression:label;
    if(labelValue&&ts.isStringLiteral(labelValue)&&value){
     // Ignore purely presentational wrappers, retaining data paths and arithmetic.
     const refs=[];function ref(v){if(ts.isPropertyAccessExpression(v)||ts.isElementAccessExpression(v)){refs.push(v.getText(ast).replace(/\?/g,''));return;}if(ts.isIdentifier(v)&&!['undefined','null'].includes(v.text))refs.push(v.text);ts.forEachChild(v,ref);}
     ref(value);const source=refs.filter(r=>!r.startsWith('fmt')&&!['num1','sharePct','pct','String'].includes(r)).join('|');
     out.push({file,label:labelValue.text,source,line:ast.getLineAndCharacterOfPosition(n.getStart(ast)).line+1});
    }
   }
  }
  ts.forEachChild(n,visit);
 }
 visit(ast);return out;
}
if(process.argv.includes('--self-test')) {
 console.log(JSON.stringify(figures('<><KpiCard label="Waiting" value={a.pending}/><KpiCard label="Waiting" value={b.backlog}/><Stat label={"Indexed"} value={a["pending"]}/><Stat label={"Indexed"} value={a["backlog"]}/></>','fixture.tsx')));
}else{
 const out=[];function walk(p){for(const ent of fs.readdirSync(p,{withFileTypes:true})){const f=path.join(p,ent.name);if(ent.isDirectory())walk(f);else if(f.endsWith('.tsx')&&!f.endsWith('.test.tsx'))out.push(...figures(fs.readFileSync(f,'utf8'),path.relative(root,f)));}}
 walk(root);console.log(JSON.stringify(out));
}
