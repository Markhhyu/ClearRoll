// Pure checks for the W/X copies. The caller supplies only synthetic data.
import { expect, it } from 'vitest';
import { type ClipboardGroup } from '@shared/clipboard';
import { decodeSidecar, encodeSidecar, newSidecar, type Sidecar } from '@shared/sidecar';
import { project } from './projection';

type Doc = Record<string, any>;
const pin = {id:'org.example.look',version:'1.0.0'};
const film = {id:'example.stock',version:'2.0.0'};
const copy = (s:any) => JSON.parse(JSON.stringify(s));
const stage = (s:Sidecar) => s;
function recipe(look=false):Doc {
  const o=copy(encodeSidecar({...structuredClone(newSidecar()),processVersion:2,state:'processed'}));
  if(look){o.packs={lut:pin};o.adjustments.lookLut={...pin,strength:37}}
  return o;
}
function test(source:Doc,target:Doc,groups:ClipboardGroup[]=['postGrade'],normalize=stage){
  const inputs=structuredClone([source,target]);
  try{
    return copy(project({groups,settings:decodeSidecar(source),sourceName:'A'},
      decodeSidecar(target),[1,2],normalize));
  }finally{
    expect([source,target]).toStrictEqual(inputs);
  }
}
function edited(o:Doc):Doc{return {...o,state:{stale:{}}}}
function mixed(){
  const b=recipe();
  b.activeVariantId='first';
  b.variants=[{id:'first',recipe:recipe(),extra:1}];
  return b;
}

it('removes both pins, retaining independent dependencies',()=>{
  const a=recipe(),b=recipe(true);
  b.packs.border=film;
  expect(test(a,b)).toStrictEqual({...edited(a),packs:{border:film}});
});
it('leaves a legacy dependency inert',()=>{
  const a=recipe(),b=recipe();b.packs={lut:pin};
  expect(test(a,b)).toBeNull();
});
it('does not arm or clear a look on cross-version paste',()=>{
  const a=recipe(),b=recipe(true);
  delete a.processVersion;
  a.adjustments.exposure=.75;
  const expected=edited(copy(b));expected.adjustments.exposure=.75;
  expect(test(a,b)).toStrictEqual(expected);
  expect(test(b,a)).toStrictEqual(edited({...a,adjustments:{...a.adjustments,exposure:0}}));
});
it('rejects a partial look activation across two versions',()=>{
  const b=mixed();delete b.variants[0].recipe.processVersion;
  expect(()=>test(recipe(true),b)).toThrow(/project/);
});
it('refuses conflicting pins or unrecognized lookup payloads',()=>{
  const a=recipe(true),b=recipe(true);
  a.packs.lut={...pin,version:'1.1.0'};
  b.adjustments.lookLut.data=[1,2];
  for(const bad of [a,b]){
    expect(()=>test(bad,recipe())).toThrow(/project/);
    expect(()=>test(recipe(),bad)).toThrow(/project/);
  }
});
it('rejects duplicate active identifiers and invalid selected containers',()=>{
  const a=recipe(),b=mixed();a.adjustments.exposure=.25;
  a.geometry.quarterTurns=2;
  expect(()=>test(a,{...recipe(),geometry:false},['geometry'])).toThrow(/project/);
  const old=recipe();delete old.geometry;old.crop=[];
  expect(()=>test(a,old,['geometry'])).toThrow(/project/);
  const c=recipe();c.adjustments.curves=[];
  expect(()=>test(c,a)).toThrow(/project/);
  expect(()=>test(a,c)).toThrow(/project/);
  b.variants.push(copy(b.variants[0]));
  expect(()=>test(a,b)).toThrow(/project/);
  for(const parent of [false,'',null,[]]){
    expect(()=>test(a,{...recipe(),adjustments:parent})).toThrow(/project/);
    const other=mixed();other.variants[0].recipe.adjustments=parent;
    expect(()=>test(a,other)).toThrow(/project/);
    const dst=recipe();dst.decode.whiteBalance='Custom';dst.decode.temperature=6300;
    expect(()=>test({...a,decode:parent},dst,['whiteBalance'])).toThrow(/project/);
    expect(()=>test({...a,params:parent},dst,['exposure'])).toThrow(/project/);
  }
});
it('blocks selected opaque local arrays on the source and on the target',()=>{
  const a=recipe(),b=recipe();a.adjustments.local=[{kind:'future'}];
  for(const pair of [[a,b],[b,a]])expect(()=>test(pair[0]!,pair[1]!,['localMasks'])).toThrow(/project/);
});
it('does not persist unrelated automatic normalization',()=>{
  const a=recipe(),b=recipe();
  a.adjustments.exposure=.5;
  b.decode.lensEffects={distortion:true,other:1};
  b.params.sceneLatitude.active=true;b.placementNeedsFit=true;b.solvedEV=.875;
  b.adjustments.local=[{kind:'future'}];
  const expected=edited(copy(b));
  expected.adjustments.exposure=.5;
  const automatic=(o:Sidecar)=>({...o,params:{...o.params,scanFilm:true,sceneLatitude:newSidecar().params.sceneLatitude}});
  expect(test(a,b,['postGrade'],automatic)).toStrictEqual(expected);
});
it('passes only placement intent and keeps target metering',()=>{
  const a=recipe(),b=recipe();a.params.sceneLatitude.highlightPullBack=.5;
  a.params.sceneLatitude.active=true;a.params.sceneLatitude.highlightKnee=3.25;
  b.solvedEV=.875;a.solvedEV=.125;
  const expected=edited(copy(b));
  expected.placementNeedsFit=true;
  expected.params.sceneLatitude.highlightPullBack=.5;
  expect(test(a,b,['scenePlacement'])).toStrictEqual(expected);
});
it('updates film dependencies and removes obsolete curated selection',()=>{
  const a=recipe(),b=recipe();
  a.packs={film};a.params.filmStock='kodak_vision3_50d';
  b.curatedLookId='builtin:fixture';b.packs={print:pin,border:pin,other:3};
  const expected=edited(copy(b));
  delete expected.curatedLookId;
  expected.params.filmStock=a.params.filmStock;
  expected.packs={film,border:pin,other:3};
  expect(test(a,b,['filmAndPaper'])).toStrictEqual(expected);
});
it('refuses broken selected pins but retains opaque unrelated pins',()=>{
  for (const name of ['film','print','border']){
    const groups:ClipboardGroup[]=name==='border'?['framing']:['filmAndPaper'];
    for (const bad of [false,{id:'old'},{...pin,extra:42}]){
      const a=recipe(),b=mixed();
      a.packs={[name]:film};
      a.adjustments.exposure=.5;
      const extra=b.variants[0].recipe;
      extra.packs={[name]:bad};
      expect(()=>test(a,b,groups)).toThrow(/project/);
      expect(()=>test(extra,a,groups)).toThrow(/project/);
      const out=test(a,b);
      expect(out.variants[0].recipe.packs).toStrictEqual(extra.packs);
    }
  }
});

it('does not conflate framing and geometry',()=>{
  const a=recipe(),b=recipe();
  a.geometry.quarterTurns=2;a.border='example';a.packs={border:film};
  b.heldCrop=copy(a.geometry);
  const result={...edited(b),packs:{border:film},border:'example'};
  expect(test(a,b,['framing'])).toStrictEqual(result);
  b.crop=copy(b.geometry.crop);delete b.geometry;
  const old:Doc={...edited(b),geometry:a.geometry};delete old.crop;
  expect(test(a,b,['geometry'])).toStrictEqual(old);
});
it('a new photo receives a full native recipe plus the change',()=>{
  const a=recipe();a.adjustments.exposure=.5;
  const t=structuredClone(newSidecar());
  const out=project({groups:['postGrade'],sourceName:'A',settings:decodeSidecar(a)},t,[1,2],stage,true);
  const expected=copy(encodeSidecar(t));expected.adjustments.exposure=.5;
  expect(copy(out)).toStrictEqual(expected);
});
