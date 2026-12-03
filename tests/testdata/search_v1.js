
(function(){
var data=null,loading=null,failed=false,box,q,res,all;
function load(){
  if(!loading){failed=false;loading=fetch("/search/index.json").then(function(r){if(!r.ok)throw new Error("HTTP "+r.status);return r.json();}).then(function(j){data=j.packages||[];show();},function(){loading=null;failed=true;show();});}
  return loading;
}
function href(e){var rel=e.path===e.module?"":e.path.slice(e.module.length+1);return "/"+e.module+"@"+e.version+(rel?"/"+rel:"")+"/index.html";}
function last(p){var i=p.lastIndexOf("/");return i<0?p:p.slice(i+1);}
function rank(t0){
  // tiers: a package named t, a package path with t, a symbol named t
  // (or a method t), a symbol or one of its dotted parts starting with t,
  // a symbol with t, a summary with t; an exact case match first in each
  var out=[],t=t0.toLowerCase();
  function add(tier,exact,len,e,s){out.push([tier*2+(exact?0:1),len,e,s]);}
  data.forEach(function(e){
    var p=e.path.toLowerCase(),n=last(p);
    if(n===t)add(0,last(e.path)===t0,n.length,e,null);else if(p.indexOf(t)>=0)add(1,e.path.indexOf(t0)>=0,p.length,e,null);
    (e.symbols||[]).forEach(function(s){
      var l=s.toLowerCase(),parts=l.split(".");
      if(l===t||parts[parts.length-1]===t)add(2,s===t0||s.endsWith("."+t0),s.length,e,s);
      else if(parts.some(function(x){return x.indexOf(t)===0;}))add(3,s.indexOf(t0)>=0,s.length,e,s);
      else if(l.indexOf(t)>=0)add(4,s.indexOf(t0)>=0,s.length,e,s);
    });
    if((e.summary||"").toLowerCase().indexOf(t)>=0)add(5,false,p.length,e,null);
  });
  out.sort(function(a,b){return a[0]-b[0]||a[1]-b[1]||(a[2].path<b[2].path?-1:a[2].path>b[2].path?1:0);});
  var seen={},keep=[];
  out.forEach(function(r){var k=r[2].path+"#"+(r[3]||"");if(!seen[k]&&keep.length<50){seen[k]=1;keep.push(r);}});
  return keep;
}
function show(){
  var t=q.value.trim();
  res.textContent="";
  if(!t){res.hidden=true;all.hidden=false;return;}
  if(!data){all.hidden=true;res.hidden=false;var w=document.createElement("li");w.className="meta";w.textContent=failed?"The search index did not load; type again to retry.":"Loading the search index...";res.appendChild(w);return;}
  var rs=rank(t);all.hidden=true;res.hidden=false;
  if(!rs.length){var li=document.createElement("li");li.className="meta";li.textContent="No package or symbol matches.";res.appendChild(li);return;}
  rs.forEach(function(r){
    var e=r[2],li=document.createElement("li"),a=document.createElement("a"),k=document.createElement("span");
    a.href=href(e)+(r[3]?"#"+encodeURIComponent(r[3]):"");
    a.textContent=r[3]?last(e.path)+"."+r[3]:e.path;
    k.className="kind";k.textContent=r[3]?e.path:(r[0]>=10?"summary":"package");
    li.appendChild(a);li.appendChild(k);
    if(!r[3]&&e.summary){var m=document.createElement("span");m.className="meta";m.style.display="block";e.summary.split("`").forEach(function(x,i,all){if(i%2&&i<all.length-1){var c=document.createElement("code");c.textContent=x;m.appendChild(c);}else m.appendChild(document.createTextNode(i%2?"`"+x:x));});li.appendChild(m);}
    res.appendChild(li);
  });
}
document.addEventListener("DOMContentLoaded",function(){
  box=document.getElementById("search");q=document.getElementById("q");res=document.getElementById("results");all=document.getElementById("all");
  if(!box||!window.fetch)return;
  box.hidden=false;
  var u=new URLSearchParams(location.search).get("q");if(u){q.value=u;load();show();}
  q.addEventListener("focus",load);
  q.addEventListener("input",function(){load();show();});
  q.addEventListener("keydown",function(ev){if(ev.key==="Enter"){var a=res.querySelector("a");if(a){ev.preventDefault();location.href=a.href;}}else if(ev.key==="Escape"){q.value="";show();}});
  document.addEventListener("keydown",function(ev){if(ev.key==="/"&&document.activeElement!==q&&!ev.ctrlKey&&!ev.metaKey&&!ev.altKey){var t=ev.target.tagName;if(t!=="INPUT"&&t!=="TEXTAREA"){ev.preventDefault();q.focus();}}});
});
})();
