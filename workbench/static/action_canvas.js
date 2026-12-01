export class ActionCanvas
{
    constructor(shell,
    {
        onChange=()=>
        {
        }
        ,
    onDispatch=()=>
        {
        }
    }
    =
    {
    }
    )
    {
        this.shell=shell;
        this.onChange=onChange;
        this.onDispatch=onDispatch;
        this.graph=
        {
            version:1,updated_at:"",nodes:[],edges:[]
        }
        ;
        this.selectedIds=new Set();
        this.selectedEdge=null;
        this.drag=null;
        this.connectingFrom=null;
        this.portDrag=null;
        this.timer=null;
        this.savePromise=Promise.resolve();
        this.history=[];
        this.lastGraph=this.getGraph();
        this.marquee=null;
        this.render();
        window.addEventListener("keydown",ev=>
        {
            const tag=document.activeElement?.tagName;if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==="z"&&!["INPUT","TEXTAREA","SELECT"].includes(tag))
            {
                ev.preventDefault();this.undo();
            }
            if(["Delete","Backspace"].includes(ev.key)&&!["INPUT","TEXTAREA","SELECT"].includes(tag))
            {
                if(this.selectedIds.size)this.removeNodes([...this.selectedIds]);else if(this.selectedEdge)
                {
                    this.graph.edges=this.graph.edges.filter(e=>e.id!==this.selectedEdge);this.selectedEdge=null;this.changed();
                }
            }
        }
        );
    }
    handleEscape()
    {
        if (this.connectingFrom || this.portDrag) {
            this.portDrag = null;
            this.setConnectingFrom(null);
            this.renderEdges();
            return true;
        }
        if (this.shell.classList.contains("canvas-fullscreen"))
        {
            this.shell.classList.remove("canvas-fullscreen");
            const expand=this.shell.querySelector("#btn-canvas-expand");
            if(expand)expand.textContent="\u653e\u5927\u753b\u5e03";
            this.render();
            return true;
        }
        return false;
    }
    setGraph(g,
    {
        selectedIds=[]
    }
    =
    {
    }
    )
    {
        this.connectingFrom = null;
        this.portDrag = null;
        this.selectionBeforeClick = null;
        this.selectedEdge = null;
        this.graph=g&&Array.isArray(g.nodes)?structuredClone(g):
        {
            version:1,updated_at:"",nodes:[],edges:[]
        }
        ;
        this.graph.edges||=[];
        this.selectedIds=new Set(selectedIds.filter(id=>this.graph.nodes.some(n=>n.id===id)));
        this.lastGraph=this.getGraph();
        this.render();
    }
    getGraph()
    {
        return structuredClone(this.graph)
    }
    getSelectedIds()
    {
        return [...this.selectedIds]
    }
    setSelectedIds(ids)
    {
        this.selectedEdge = null;
        this.selectionBeforeClick = null;
        this.selectedIds=new Set(ids.filter(id=>this.graph.nodes.some(n=>n.id===id)));
        this.render()
    }
    async flush()
    {
        clearTimeout(this.timer);
        this.queueSave();
        await this.savePromise
    }
    queueSave()
    {
        this.graph.updated_at=new Date().toISOString();
        const st=this.shell.querySelector("#canvas-save-state");
        if(st)st.textContent="\u4fdd\u5b58\u4e2d\u2026";
        this.savePromise=Promise.resolve(this.onChange(this.getGraph())).then(()=>
        {
            if(st)st.textContent="\u5df2\u4fdd\u5b58"
        }
        )
    .catch(e=>
        {
            if(st)st.textContent="\u4fdd\u5b58\u5931\u8d25";throw e
        }
        )
    }
    changed(hist=true,draw=true)
    {
        if(hist)
        {
            this.history.push(this.lastGraph);
            if(this.history.length>25)this.history.shift()
        }
        this.lastGraph=this.getGraph();
        clearTimeout(this.timer);
        this.timer=setTimeout(()=>this.queueSave(),450);
        if(draw)this.render()
    }
    undo()
    {
        const g=this.history.pop();
        if(g)
        {
            this.graph=structuredClone(g);
            this.changed(false)
        }
    }
    add(owner="agent",x=28+(this.graph.nodes.length%3)*256,y=28+Math.floor(this.graph.nodes.length/3)*128)
    {
        const id="n_"+Date.now()+"_"+Math.floor(Math.random()*1000);
        this.graph.nodes.push(
        {
            id,text:"\u65b0\u6b65\u9aa4",owner,status:"todo",blocker:"",agents:[],x,y,w:216,updated_at:new Date().toISOString()
        }
        );
        this.selectedIds=new Set([id]);
        this.selectedEdge=null;
        this.changed();
        requestAnimationFrame(()=>this.shell.querySelector("#node-text")?.focus())
    }
    esc(v)
    {
        return String(v??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
  tri(n){return '<button class="node-blocker-tri" title="'+this.esc(n.blocker)+'" aria-label="\u5835\u70b9\uff1a'+this.esc(n.blocker)+'" data-blocker="'+this.esc(n.id)+'"><svg viewBox="0 0 28 26" width="28" height="26"><path d="M14 2 26 24H2z" fill="#EF4444" stroke="#fff" stroke-width="2" stroke-linejoin="round"/><text x="14" y="19" text-anchor="middle" font-size="14" font-weight="800" fill="#fff">!</text></svg></button>'}
  nodeHtml(n){const sel=this.selectedIds.has(n.id);return '<div class="canvas-node owner-'+n.owner+' status-'+n.status+(sel?' is-selected':'')+(this.connectingFrom===n.id?' is-connecting':'')+'" data-node="'+this.esc(n.id)+'" style="left:'+n.x+'px;top:'+n.y+'px;width:'+(n.w||216)+'px"><div class="node-head"><button class="node-owner" data-owner="'+this.esc(n.id)+'">'+(n.owner==="agent"?"Agent \u8d1f\u8d23":"\u4eba\u8d1f\u8d23")+'</button><button class="node-status" data-status="'+this.esc(n.id)+'">'+({todo:"\u5f85\u529e",in_progress:"\u8fdb\u884c\u4e2d",done:"\u5df2\u5b8c\u6210"}[n.status]||"\u5f85\u529e")+'</button></div>'+((n.owner==="agent"&&n.agents&&n.agents.length)?'<div class="node-agents">'+this.esc(n.agents.join("、"))+'</div>':"")+'<div class="node-text">'+this.esc(n.text)+'</div>'+(n.blocker?this.tri(n):"")+'<button class="node-port port-top" data-port="'+this.esc(n.id)+'"></button><button class="node-port port-right" data-port="'+this.esc(n.id)+'"></button><button class="node-port port-bottom" data-port="'+this.esc(n.id)+'"></button><button class="node-port port-left" data-port="'+this.esc(n.id)+'"></button></div>'}
  render(){const stage=this.shell.querySelector("#action-canvas-stage"),layer=this.shell.querySelector("#action-canvas-nodes"),svg=this.shell.querySelector("#action-canvas-svg"),w=Math.max(900,...this.graph.nodes.map(n=>n.x+(n.w||216)+100)),h=Math.max(420,...this.graph.nodes.map(n=>n.y+190));stage.style.width=w+"px";stage.style.height=h+"px";svg.setAttribute("width",w);svg.setAttribute("height",h);layer.innerHTML=this.graph.nodes.map(n=>this.nodeHtml(n)).join("");requestAnimationFrame(()=>this.renderEdges());this.renderSelection();this.bindEvents()}
  renderSelection(){const layer=this.shell.querySelector("#action-canvas-nodes");for(const node of layer.children)node.classList.toggle("is-selected",this.selectedIds.has(node.dataset.node));const stats=this.shell.querySelector("#canvas-stats");if(stats)stats.textContent=this.graph.nodes.length+" \u6b65 \u00b7 "+this.graph.edges.length+" \u6761\u5173\u7cfb";const db=this.shell.querySelector("#btn-canvas-dispatch");if(db){db.disabled=!this.selectedIds.size;db.textContent=this.selectedIds.size?"\u5bf9\u6b64\u6d3e\u5355 ("+this.selectedIds.size+")":"\u5bf9\u6b64\u6d3e\u5355";}const info=this.shell.querySelector("#canvas-selection-info");if(info)info.textContent=this.selectedIds.size?"\u5df2\u9009 "+this.selectedIds.size+" \u6b65":"";const c=this.shell.querySelector("#btn-canvas-clear-sel");if(c)c.disabled=!this.selectedIds.size;this.renderInspector()}
  renderEdges(){const svg=this.shell.querySelector("#action-canvas-svg"),layer=this.shell.querySelector("#action-canvas-nodes"),p={};for(const n of this.graph.nodes){const el=layer.querySelector('[data-node="'+CSS.escape(n.id)+'"]'),w=el?.offsetWidth||n.w||216,h=el?.offsetHeight||86;p[n.id]={x:n.x,y:n.y,w,h,cx:n.x+w/2,cy:n.y+h/2}}const marker=(id,color,orient="auto")=>'<marker id="'+id+'" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="'+orient+'"><path d="M0,0 L8,4 L0,8z" fill="'+color+'"/></marker>';let out='<defs>'+marker("ag-arrow","#64748b")+marker("ag-start","#64748b","auto-start-reverse")+marker("ag-arrow-sel","#1f5eff")+marker("ag-start-sel","#1f5eff","auto-start-reverse")+'</defs>';for(const e of this.graph.edges){const a=p[e.from],b=p[e.to];if(!a||!b)continue;const dx=b.cx-a.cx,dy=b.cy-a.cy,hor=Math.abs(dx)>=Math.abs(dy);let x1,y1,x2,y2;if(hor){const q=dx>=0?1:-1;x1=a.cx+q*a.w/2;y1=a.cy;x2=b.cx-q*b.w/2;y2=b.cy}else{const q=dy>=0?1:-1;x1=a.cx;y1=a.cy+q*a.h/2;x2=b.cx;y2=b.cy-q*b.h/2}const z=Math.max(35,Math.abs(hor?x2-x1:y2-y1)*.4),c1x=hor?x1+Math.sign(dx||1)*z:x1,c1y=hor?y1:y1+Math.sign(dy||1)*z,c2x=hor?x2-Math.sign(dx||1)*z:x2,c2y=hor?y2:y2-Math.sign(dy||1)*z,d="M"+x1+","+y1+" C"+c1x+","+c1y+" "+c2x+","+c2y+" "+x2+","+y2,sel=e.id===this.selectedEdge;out+='<g class="canvas-edge '+(sel?"is-selected":"")+'" data-edge="'+this.esc(e.id)+'"><path class="edge-hit" d="'+d+'"/><path class="edge-visible" '+(e.style==="dashed"?'stroke-dasharray="6 4"':"")+(e.style==="line"?"":' marker-end="url(#'+(sel?"ag-arrow-sel":"ag-arrow")+')"')+(e.style==="bi_arrow"?' marker-start="url(#'+(sel?"ag-start-sel":"ag-start")+')"':"")+' d="'+d+'"/>'+(e.label?'<text x="'+((x1+x2)/2)+'" y="'+((y1+y2)/2-7)+'" class="edge-label">'+this.esc(e.label)+'</text>':"")+"</g>"}svg.innerHTML=out}
  updateNode(n){const el=this.shell.querySelector('[data-node="'+CSS.escape(n.id)+'"]');if(!el)return;el.classList.toggle("owner-agent",n.owner==="agent");el.classList.toggle("owner-human",n.owner==="human");["todo","in_progress","done"].forEach(s=>el.classList.toggle("status-"+s,n.status===s));el.querySelector(".node-text").textContent=n.text;el.querySelector("[data-owner]").textContent=n.owner==="agent"?"Agent \u8d1f\u8d23":"\u4eba\u8d1f\u8d23";el.querySelector("[data-status]").textContent=({todo:"\u5f85\u529e",in_progress:"\u8fdb\u884c\u4e2d",done:"\u5df2\u5b8c\u6210"}[n.status]||"\u5f85\u529e");let t=el.querySelector(".node-blocker-tri");if(n.blocker&&!t){el.insertAdjacentHTML("beforeend",this.tri(n));t=el.querySelector(".node-blocker-tri")}if(!n.blocker&&t)t.remove();else if(t){t.title=n.blocker;t.setAttribute("aria-label","\u5835\u70b9\uff1a"+n.blocker)}}
  agentOptions(){const l=typeof this.getAgents==="function"?this.getAgents():[];return Array.isArray(l)?l:[]}
  agentPickerHtml(n){
    if(n.owner!=="agent")return "";
    const opts=this.agentOptions(),picked=Array.isArray(n.agents)?n.agents:[];
    if(!opts.length)return "";
    const chips=opts.map(a=>'<button type="button" class="agent-chip '+(picked.includes(a)?"selected":"")+'" data-node-agent="'+this.esc(a)+'">'+(picked.includes(a)?"✓ ":"")+this.esc(a)+'</button>').join("");
    return '<div class="inspector-field col-full"><label class="inspector-field-label">负责 Agent</label><div class="agent-pills" data-agent-picker>'+chips+'</div></div>';
  }
  renderInspector(){const box=this.shell.querySelector("#action-canvas-inspector"),ids=[...this.selectedIds];if(!this.selectedEdge&&!ids.length){box.innerHTML="";box.style.display="none";return}box.style.display="";if(this.selectedEdge){const e=this.graph.edges.find(x=>x.id===this.selectedEdge);if(e){const fromNode=this.graph.nodes.find(n=>n.id===e.from),toNode=this.graph.nodes.find(n=>n.id===e.to);const fromText=this.esc((fromNode?.text||e.from).slice(0,18)),toText=this.esc((toNode?.text||e.to).slice(0,18));box.innerHTML='<div class="inspector-card inspector-edge-card"><div class="inspector-card-header"><div class="inspector-header-left"><span class="inspector-card-title">\u8fde\u7ebf\u5c5e\u6027</span><span class="inspector-edge-flow">'+fromText+' <span class="flow-arrow">\u2192</span> '+toText+'</span></div><div class="inspector-header-actions"><button type="button" class="btn-subtle" data-reverse>\u53cd\u8f6c\u65b9\u5411</button><button type="button" class="btn-subtle danger" data-delete-edge>\u5220\u9664\u8fde\u7ebf</button></div></div><div class="inspector-card-body"><div class="inspector-field"><span class="inspector-field-label">\u7ebf\u578b\u6837\u5f0f</span><div class="style-segmented-group"><button type="button" class="seg-btn '+(e.style==="arrow"?"active":"")+'" data-style="arrow">\u2192 \u5355\u5411</button><button type="button" class="seg-btn '+(e.style==="dashed"?"active":"")+'" data-style="dashed">\u21e2 \u865a\u7ebf</button><button type="button" class="seg-btn '+(e.style==="bi_arrow"?"active":"")+'" data-style="bi_arrow">\u21c4 \u53cc\u5411</button><button type="button" class="seg-btn '+(e.style==="line"?"active":"")+'" data-style="line">\u2014 \u65e0\u7bad\u5934</button></div></div><div class="inspector-field flex-1"><label class="inspector-field-label" for="edge-label">\u5173\u7cfb\u6807\u7b7e\uff08\u53ef\u9009\uff09</label><input id="edge-label" class="inspector-input" type="text" placeholder="\u5982\uff1a\u4f9d\u8d56 / \u4ea7\u51fa / \u5ba1\u6279" value="'+this.esc(e.label||"")+'" /></div></div></div>';box.querySelectorAll("[data-style]").forEach(b=>b.onclick=()=>{e.style=b.dataset.style;this.changed()});box.querySelector("#edge-label").oninput=v=>{e.label=v.target.value.slice(0,32);this.renderEdges();this.changed(true,false)};box.querySelector("[data-reverse]").onclick=()=>{[e.from,e.to]=[e.to,e.from];this.changed()};box.querySelector("[data-delete-edge]").onclick=()=>{this.graph.edges=this.graph.edges.filter(x=>x.id!==e.id);this.selectedEdge=null;this.changed()};return}}if(ids.length>1){box.innerHTML='<div class="inspector-card inspector-batch-card"><div class="inspector-card-header"><span class="inspector-card-title">\u6279\u91cf\u64cd\u4f5c\uff08\u5df2\u9009 '+ids.length+' \u6b65\uff09</span><div class="inspector-header-actions"><button type="button" class="btn-subtle" data-owner-batch="agent">\u8bbe\u4e3a Agent</button><button type="button" class="btn-subtle" data-owner-batch="human">\u8bbe\u4e3a\u4eba\u8d1f\u8d23</button><button type="button" class="btn-subtle" data-chain>\u4e32\u8054\u7bad\u5934</button><button type="button" class="btn-subtle danger" data-delete-batch>\u6279\u91cf\u5220\u9664</button></div></div></div>';box.querySelectorAll("[data-owner-batch]").forEach(b=>b.onclick=()=>{this.graph.nodes.filter(n=>this.selectedIds.has(n.id)).forEach(n=>n.owner=b.dataset.ownerBatch);this.changed()});box.querySelector("[data-chain]").onclick=()=>{const a=[...this.selectedIds];for(let i=0;i<a.length-1;i++)this.graph.edges.push({id:"e_"+Date.now()+"_"+i,from:a[i],to:a[i+1],style:"arrow",label:""});this.changed()};const _dp=box.querySelector("[data-dispatch]");if(_dp)_dp.onclick=()=>this.onDispatch();box.querySelector("[data-delete-batch]").onclick=()=>this.removeNodes([...this.selectedIds]);return}const n=this.graph.nodes.find(x=>x.id===ids[0]);const statusText=({todo:"\u5f85\u529e",in_progress:"\u8fdb\u884c\u4e2d",done:"\u5df2\u5b8c\u6210"}[n.status]||"\u5f85\u529e");box.innerHTML='<div class="inspector-card inspector-node-card"><div class="inspector-card-header"><div class="inspector-header-left"><span class="inspector-card-title">\u7f16\u8f91\u6b65\u9aa4</span></div><div class="inspector-header-actions"><button type="button" class="btn-subtle" data-clear '+(n.blocker?"":"disabled")+'>\u6e05\u9664\u5835\u70b9</button><button type="button" class="btn-subtle danger" data-delete>\u5220\u9664\u65b9\u6846</button></div></div><div class="inspector-card-grid"><div class="inspector-field col-full"><label class="inspector-field-label" for="node-text">\u6b65\u9aa4\u5185\u5bb9</label><textarea id="node-text" class="inspector-textarea" rows="2">'+this.esc(n.text)+'</textarea></div><div class="inspector-field"><label class="inspector-field-label" for="node-owner">\u8d1f\u8d23\u65b9</label><select id="node-owner" class="inspector-select"><option value="agent">Agent \u8d1f\u8d23</option><option value="human">\u4eba\u8d1f\u8d23</option></select></div><div class="inspector-field"><label class="inspector-field-label" for="node-status">\u72b6\u6001</label><select id="node-status" class="inspector-select"><option value="todo">\u5f85\u529e</option><option value="in_progress">\u8fdb\u884c\u4e2d</option><option value="done">\u5df2\u5b8c\u6210</option></select></div>'+this.agentPickerHtml(n)+'<div class="inspector-field col-full"><label class="inspector-field-label" for="node-blocker">\u5835\u70b9\u8bf4\u660e\uff08\u65e0\u5835\u70b9\u5219\u7559\u7a7a\uff09</label><textarea id="node-blocker" class="inspector-textarea" rows="1" placeholder="\u82e5\u9047\u5230\u5361\u70b9\u6216\u5916\u90e8\u4f9d\u8d56\u672a\u5230\u4f4d\uff0c\u5728\u6b64\u8bf4\u660e">'+this.esc(n.blocker||"")+'</textarea></div></div></div>';box.querySelector("#node-owner").value=n.owner;box.querySelector("#node-status").value=n.status;box.querySelector("#node-text").oninput=ev=>{n.text=ev.target.value;this.updateNode(n);this.renderEdges();this.changed(true,false)};box.querySelector("#node-blocker").oninput=ev=>{n.blocker=ev.target.value;this.updateNode(n);this.changed(true,false)};box.querySelector("#node-owner").onchange=ev=>{n.owner=ev.target.value;if(n.owner!=="agent")n.agents=[];this.updateNode(n);this.changed(true,false);this.renderInspector()};box.querySelector("#node-status").onchange=ev=>{n.status=ev.target.value;this.updateNode(n);this.changed(true,false)};box.querySelector("[data-clear]").onclick=()=>{n.blocker="";box.querySelector("#node-blocker").value="";this.updateNode(n);this.changed()};box.querySelector("[data-delete]").onclick=()=>this.removeNodes([n.id]);box.querySelectorAll("[data-node-agent]").forEach(btn=>{btn.onclick=()=>{const a=btn.dataset.nodeAgent,cur=Array.isArray(n.agents)?n.agents.slice():[];const i=cur.indexOf(a);if(i>=0)cur.splice(i,1);else cur.push(a);n.agents=cur;this.render();this.changed()}})}
  removeNodes(ids){const s=new Set(ids);this.graph.nodes=this.graph.nodes.filter(n=>!s.has(n.id));this.graph.edges=this.graph.edges.filter(e=>!s.has(e.from)&&!s.has(e.to));this.selectedIds.clear();if(s.has(this.connectingFrom))this.setConnectingFrom(null);this.changed()}
  setConnectingFrom(id) {
    this.connectingFrom = id;
    for (const node of this.shell.querySelectorAll("[data-node]")) {
      node.classList.toggle("is-connecting", node.dataset.node === id);
    }
  }

  connectTo(id) {
    const from = this.connectingFrom;
    this.setConnectingFrom(null);
    if (from === id || !this.graph.nodes.some(node => node.id === from)) return;
    const existing = this.graph.edges.find(edge => edge.from === from && edge.to === id && edge.style === "arrow");
    if (existing) return;
    this.graph.edges.push({id: "e_" + Date.now(), from, to: id, style: "arrow", label: ""});
    this.changed();
  }

  bindEvents(){const layer=this.shell.querySelector("#action-canvas-nodes"),stage=this.shell.querySelector("#action-canvas-stage"),marq=stage.querySelector("#action-canvas-marquee");stage.onpointerdown=ev=>{if(ev.button !== 0 || ev.target.closest("[data-node],[data-edge]"))return;this.setConnectingFrom(null);this.selectionBeforeClick=null;this.selectedEdge=null;marq.style.width="0px";marq.style.height="0px";const r=stage.getBoundingClientRect();this.marquee={x:ev.clientX-r.left,y:ev.clientY-r.top,add:ev.shiftKey||ev.ctrlKey||ev.metaKey};if(!this.marquee.add)this.selectedIds.clear();stage.setPointerCapture(ev.pointerId);marq.classList.remove("hidden")};stage.onpointermove=ev=>{if(this.portDrag){const r=stage.getBoundingClientRect();if(Math.hypot(ev.clientX-this.portDrag.clientX,ev.clientY-this.portDrag.clientY)<4)return;this.portDrag.x=ev.clientX-r.left;this.portDrag.y=ev.clientY-r.top;this.renderEdges();this.shell.querySelector("#action-canvas-svg").insertAdjacentHTML("beforeend",'<path class="edge-preview" d="M'+this.portDrag.sx+','+this.portDrag.sy+' L'+this.portDrag.x+','+this.portDrag.y+'"/>');return}if(this.marquee){const r=stage.getBoundingClientRect(),x=ev.clientX-r.left,y=ev.clientY-r.top;marq.style.left=Math.min(x,this.marquee.x)+"px";marq.style.top=Math.min(y,this.marquee.y)+"px";marq.style.width=Math.abs(x-this.marquee.x)+"px";marq.style.height=Math.abs(y-this.marquee.y)+"px"}};stage.onpointerup=ev=>{if (this.portDrag) {
      const drag = this.portDrag;
      this.portDrag = null;
      const target = document.elementFromPoint(ev.clientX, ev.clientY)?.closest("[data-node]");
      const moved = Math.hypot(ev.clientX - drag.clientX, ev.clientY - drag.clientY) >= 4;
      this.renderEdges();
      if (moved) {
        this.setConnectingFrom(drag.id);
        if (target && target.dataset.node !== drag.id) this.connectTo(target.dataset.node);
        else this.setConnectingFrom(null);
      } else if (this.connectingFrom) {
        this.connectTo(drag.id);
      } else {
        this.setConnectingFrom(drag.id);
      }
      return;
    }if(this.marquee){const m=this.marquee,r={left:parseFloat(marq.style.left)||m.x,top:parseFloat(marq.style.top)||m.y,width:parseFloat(marq.style.width)||0,height:parseFloat(marq.style.height)||0};if(r.width>4||r.height>4)for(const n of this.graph.nodes)if(n.x<r.left+r.width&&n.x+(n.w||216)>r.left&&n.y<r.top+r.height&&n.y+112>r.top)this.selectedIds.add(n.id);this.marquee=null;marq.classList.add("hidden");this.render()}};layer.onpointerdown = ev => {
      if (ev.button !== 0) return;
      const port = ev.target.closest("[data-port]");
      const card = ev.target.closest("[data-node]");
      if (!card) return;
      if (port) {
        const rect = port.getBoundingClientRect();
        const stageRect = stage.getBoundingClientRect();
        this.portDrag = {
          id: port.dataset.port, clientX: ev.clientX, clientY: ev.clientY,
          sx: rect.left - stageRect.left + rect.width / 2,
          sy: rect.top - stageRect.top + rect.height / 2
        };
        layer.setPointerCapture(ev.pointerId);
        return;
      }
      if (this.connectingFrom || ev.target.closest("button") || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
      const id = card.dataset.node;
      const node = this.graph.nodes.find(item => item.id === id);
      this.drag = {id, sx: ev.clientX, sy: ev.clientY, ox: node.x, oy: node.y, moved: false};
    };
    layer.onpointermove=ev=>{if(!this.drag)return;const dx=ev.clientX-this.drag.sx,dy=ev.clientY-this.drag.sy;if(!this.drag.moved&&Math.hypot(dx,dy)<4)return;if(!this.drag.moved){layer.setPointerCapture(ev.pointerId);this.drag.moved=true;if(!this.selectedIds.has(this.drag.id))this.selectedIds=new Set([this.drag.id]);this.selectedEdge=null;this.renderSelection();}const n=this.graph.nodes.find(x=>x.id===this.drag.id);n.x=Math.max(12,this.drag.ox+dx);n.y=Math.max(12,this.drag.oy+dy);const el=layer.querySelector('[data-node="'+CSS.escape(n.id)+'"]');el.style.left=n.x+"px";el.style.top=n.y+"px";this.renderEdges()};layer.onpointerleave=()=>{if(!this.drag?.moved)this.drag=null};layer.onpointerup=()=>{if(this.drag){const moved=this.drag.moved;this.drag=null;if(moved)this.changed()}};layer.onpointercancel=ev=>{if(this.portDrag){if(layer.hasPointerCapture(ev.pointerId))layer.releasePointerCapture(ev.pointerId);this.portDrag=null;this.renderEdges()}this.drag=null};layer.onclick=ev=>{if (ev.target.closest("[data-port]")) return;
      const node = ev.target.closest("[data-node]");
      if (node && this.connectingFrom) {
        this.selectionBeforeClick = null;
        this.connectTo(node.dataset.node);
        return;
      }
      const b=ev.target.closest("[data-blocker]");if(b){this.selectedIds=new Set([b.dataset.blocker]);this.selectedEdge=null;this.render();this.shell.querySelector("#node-blocker")?.focus();return}const o=ev.target.closest("[data-owner]");if(o){const n=this.graph.nodes.find(x=>x.id===o.dataset.owner);this.selectedEdge=null;n.owner=n.owner==="agent"?"human":"agent";this.updateNode(n);this.changed();return}const st=ev.target.closest("[data-status]");if(st){const n=this.graph.nodes.find(x=>x.id===st.dataset.status);this.selectedEdge=null;n.status=({todo:"in_progress",in_progress:"done",done:"todo"})[n.status];this.updateNode(n);this.changed();return}if (!node || ev.detail > 1) return;
      const id = node.dataset.node;
      // Preserve the selection before the first click so a double-click can toggle the card.
      this.selectionBeforeClick = {id, ids: new Set(this.selectedIds)};
      if (ev.ctrlKey || ev.metaKey || ev.shiftKey) {
        if (this.selectedIds.has(id)) this.selectedIds.delete(id);
        else this.selectedIds.add(id);
      } else if (!this.selectedIds.has(id)) {
        this.selectedIds = new Set([id]);
      }
      this.selectedEdge = null;
      this.renderSelection();
    };
    layer.ondblclick = ev => {
      const node = ev.target.closest("[data-node]");
      if (!node || ev.target.closest("button")) return;
      const id = node.dataset.node;
      if (this.selectionBeforeClick?.id === id) {
        this.selectedIds = this.selectionBeforeClick.ids;
      }
      this.selectionBeforeClick = null;
      if (this.selectedIds.has(id)) this.selectedIds.delete(id);
      else this.selectedIds.add(id);
      this.selectedEdge = null;
      this.renderSelection();
    };
    this.shell.querySelector("#action-canvas-svg").onclick=ev=>{const e=ev.target.closest("[data-edge]");if(e){this.selectedEdge=e.dataset.edge;this.selectedIds.clear();this.render()}};this.shell.querySelector("#btn-canvas-select-agent").onclick = () => {
      this.setSelectedIds(this.graph.nodes.filter(node => node.owner === "agent").map(node => node.id));
    };
    const clear=this.shell.querySelector("#btn-canvas-clear-sel");if(clear)clear.onclick=()=>{this.selectedIds.clear();this.render()};const expand=this.shell.querySelector("#btn-canvas-expand");if(expand)expand.onclick=()=>{this.shell.classList.toggle("canvas-fullscreen");expand.textContent=this.shell.classList.contains("canvas-fullscreen")?"\u9000\u51fa\u5168\u5c4f":"\u653e\u5927\u753b\u5e03";this.render()}}
  autoLayout(){const ids=this.graph.nodes.map(n=>n.id),deg=new Map(ids.map(i=>[i,0])),out=new Map(ids.map(i=>[i,[]]));for(const e of this.graph.edges.filter(e=>["arrow","dashed"].includes(e.style)))if(out.has(e.from)&&deg.has(e.to)){out.get(e.from).push(e.to);deg.set(e.to,deg.get(e.to)+1)}const q=ids.filter(i=>!deg.get(i)),level=new Map(q.map(i=>[i,0]));
    let visited=0;
    while(q.length){const i=q.shift();visited++;for(const j of out.get(i)){level.set(j,Math.max(level.get(j)||0,(level.get(i)||0)+1));deg.set(j,deg.get(j)-1);if(!deg.get(j))q.push(j)}}
    /* 连线成环时算不出层级，退回按卡片顺序分行（与工具条原行为一致） */
    if(visited!==ids.length)ids.forEach((i,idx)=>level.set(i,idx%3));
    /* 按实测尺寸排布，不再写死列行间距：
       列横坐标 = 前面各列实测最大宽度累加 + GAP_X；
       行纵坐标 = 同列前面各节点实测高度累加 + GAP_Y。
       原先的 280 / 132 是按节点最小尺寸（216×86）定的间距，而节点宽度由内容撑开、
       高度随文案折行变化，只要同列节点比 132 高或同排节点比 280 宽就必然叠在一起。
       间隙取现有视觉节奏里的两档：列 56、行 48。 */
    const GAP_X=56,GAP_Y=48,PAD=28;
    const measure=n=>{const el=this.shell.querySelector('[data-node="'+CSS.escape(n.id)+'"]'),w=el?el.offsetWidth:0,h=el?el.offsetHeight:0;return{w:w||n.w||216,h:h||86}};
    const cols=new Map();
    for(const n of this.graph.nodes){const c=level.get(n.id)||0;if(!cols.has(c))cols.set(c,[]);cols.get(c).push(n)}
    let x=PAD;
    for(const c of [...cols.keys()].sort((a,b)=>a-b)){let y=PAD,colW=0;for(const n of cols.get(c)){const s=measure(n);n.x=x;n.y=y;y+=s.h+GAP_Y;if(s.w>colW)colW=s.w}x+=colW+GAP_X}
    this.changed()}
}
