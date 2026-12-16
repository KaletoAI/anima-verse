import{z as e}from"./planGeometry-BjOhFR-5.js";function t(e){return(e||[]).slice(0,64)}function n(e){return(e||[]).map(t).filter(e=>e.length>=3).slice(0,16)}function r(e,t){return typeof e==`number`&&Number.isFinite(e)&&e>0?e*t:0}var i=`
  vec2 clipP = vec2( vClipWorld.x, vClipWorld.z );
  bool clipInside = false;
  vec2 clipPrev = uClip[ CLIP_N - 1 ];
  for ( int i = 0; i < CLIP_N; i ++ ) {
    vec2 clipCur = uClip[ i ];
    if ( ( ( clipCur.y > clipP.y ) != ( clipPrev.y > clipP.y ) ) &&
         ( clipP.x < ( clipPrev.x - clipCur.x ) * ( clipP.y - clipCur.y ) /
                     ( clipPrev.y - clipCur.y ) + clipCur.x ) ) {
      clipInside = ! clipInside;
    }
    clipPrev = clipCur;
  }
  if ( ! clipInside ) discard;
`;function a(e,n,r){let a=t(r);if(a.length<3)return;let o=a.length,s={value:a.map(t=>new e.Vector2(t[0],t[1]))},c=e=>{e.uniforms.uClip=s,e.vertexShader=`varying vec3 vClipWorld;\n${e.vertexShader}`.replace(`#include <project_vertex>`,`#include <project_vertex>
	vClipWorld = ( modelMatrix * vec4( transformed, 1.0 ) ).xyz;`);let t=`#define CLIP_N ${o}\nuniform vec2 uClip[ CLIP_N ];\nvarying vec3 vClipWorld;
`+e.fragmentShader;e.fragmentShader=t.includes(`#include <clipping_planes_fragment>`)?t.replace(`#include <clipping_planes_fragment>`,`${i}\n#include <clipping_planes_fragment>`):t.replace(`void main() {`,`void main() {\n${i}`)};n.traverse(t=>{let n=t;if(!n.isMesh)return;let r=t=>{let n=t.clone();return n.side=e.DoubleSide,n.userData={...n.userData,__clipClone:!0},n.onBeforeCompile=c,n.customProgramCacheKey=()=>`clip:${o}`,n.needsUpdate=!0,n};n.material=Array.isArray(n.material)?n.material.map(r):r(n.material)})}function o(e){e.traverse(e=>{let t=e;if(!t.isMesh)return;let n=Array.isArray(t.material)?t.material:[t.material];for(let e of n)e?.userData?.__clipClone&&e.dispose?.()})}function s(t,n,r,i={}){let{clone:o=!0,clip:s=!0}=i,c=new t.Group;c.add(o?n.clone(!0):n),c.updateMatrixWorld(!0);let l=[];c.traverse(e=>{let t=e,n;t.boundingBox===void 0?t.geometry&&(t.geometry.boundingBox===null&&t.geometry.computeBoundingBox(),n=t.geometry.boundingBox):(t.boundingBox===null&&t.computeBoundingBox?.(),n=t.boundingBox),n&&!n.isEmpty()&&l.push({min:n.min.toArray(),max:n.max.toArray(),matrix:t.matrixWorld.elements.slice()})});let u=e(r,l),d=e=>(e||0)*Math.PI/180;c.rotation.order=`YXZ`,c.rotation.set(d(r.fix_euler?.x),d(r.fix_euler?.y),d(r.fix_euler?.z)),c.position.fromArray(u.fixPos);let f=new t.Group;f.add(c),f.scale.fromArray(u.fitScale);let p=new t.Group;p.add(f),p.rotation.y=d(r.yaw_deg);let m=new t.Group;return m.add(p),m.scale.setScalar(u.outerScale),m.updateMatrixWorld(!0),m.position.fromArray(u.outerPos),s&&r.clip_outline?.length&&a(t,m,r.clip_outline),m}var c=[`full`,`low`];function l(e,t=`full`){if(!e)return``;let n=[t,...c,...Object.keys(e)];for(let t of n){let n=e[t];if(n)return n}return``}function u(e,t=`full`){let n=e.model_variants;if(!Array.isArray(n)||n.length===0)return l(e.variants,t);let r=n.length,i=Number(e.variant);return l(n[Number.isFinite(i)?(i%r+r)%r:0]||e.variants,t)}export{o as a,a as i,l as n,r as o,s as r,n as s,u as t};
//# sourceMappingURL=types-9hYmpHNs.js.map