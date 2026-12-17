import { $,root,page,esc,options,btn,field,picker,title,blank,tag,table,time,age,state,allowed,siblings,api,request,run,dialog,note,announce,fail } from "./workbench.js"
let catalog,art,base,selected=-1,zoom=1,tab="private",past=[],future=[],draftChanged=false
const round=n=>Math.round(n*100)/100
const dims=a=>`${a.width} × ${a.height} mm`
const param=new URLSearchParams(location.search)
const sampleKeys=a=>Array.from(new Set([...([a.source,...a.items.map(i=>i.text)].join("\n")).matchAll(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g)].map(m=>m[1])))
const library=()=>request("/labels")
function openEditor(value,previous=null) {
    art=structuredClone(value)
    base=previous
    selected=art.items.length?0:-1
    past=[];future=[];zoom=1;draftChanged=false
    drawEditor()
}
function preserve(){
    past.push(structuredClone(art));future=[];draftChanged=true
}
function snapshotOf(design,id){return design.versions.find(v=>v.id===id)}
function reviewStyles(){
    if(!catalog.review.length)return ""
    const rows=catalog.review.map(s=>`<tr><td>${esc(s.name)}</td><td>${esc([...s.graphics,...s.commands].join(", ")||"No external reference identified")}</td></tr>`).join("")
    return `<details class="zd-panel zd-pad"><summary>Packaged ZPL · ${catalog.review.length} styles need owner review</summary>
        <p>Confirm stock size, printhead density and assets before creating a separate design. These files are excluded from automatic import.</p>
        ${table(["Source","References to review"],rows)}</details>`
}
function overview(){
    const can=allowed("design")
    const first=!catalog.designs.length&&(can||allowed("activate"))
    const items=tab==="private"?catalog.designs:Object.values(catalog.public)
    const tiles=items.map((d,i)=>{
        const isPublic=tab==="public"
        const active=isPublic?null:snapshotOf(d,d.active)
        const v=isPublic?d:active||d.versions[0],a=v.art
        return `<article class="zd-panel zd-pad zd-stack" data-label-search="${esc([a.name,dims(a),d.home].join(" ").toLowerCase())}">
          <div class="zd-tools"><h2>${esc(a.name)}</h2>${isPublic?tag("Public · r"+d.revision,"blue"):active?tag("Active · v"+active.number,"good"):tag("Draft","pending")}</div>
          <div class="zd-stage" style="min-height:140px;height:156px;padding:14px"></div>
          <div class="zd-tools"><b>${dims(a)} · ${a.density} dots/mm</b><small>${isPublic?esc(d.license):`${esc(d.home)} · v${v.number}`}</small></div>
          <div class="zd-actions">${isPublic?((can||allowed("activate"))?btn("import:"+i,"Preview & import","zd-primary"):""):btn("history:"+i,"Versions")}
          ${can?btn("open:"+i,isPublic?"Open copy":"Edit latest","zd-plain"):""}
          ${!isPublic&&active&&state.lab.library==="versioned"&&allowed("print")?`<a class="zd-button" href="/print?lab=${encodeURIComponent(state.lab.code)}&label_zpl_style=${encodeURIComponent(d.name)}">Print</a>`:""}</div>
        </article>`
    }).join("")
    page.innerHTML=title("Labels",`Manage designs and the version used by ${state.lab.code}.`,can?btn("new","New design","zd-primary"):"")+
      `<div class="zd-stack"><div class="zd-tools"><div class="zd-tabs"><button data-act="private" aria-pressed="${tab==="private"}">Private · ${catalog.designs.length}</button><button data-act="public" aria-pressed="${tab==="public"}">Public library</button></div>
      <input type="search" placeholder="Find a name or size…" id="design-search" aria-label="Find a label by name or size">
      ${allowed("design")&&allowed("migrate")&&catalog.existing.length?btn("migrate","Import existing template"):""}</div>
      ${state.lab.library==="existing"?'<div class="zd-banner pending">Named jobs still use the existing library until the lab switches to versioned printing.</div>':""}
      ${first?`<section class="zd-panel zd-pad zd-stack"><h2>Set up the first label for ${esc(state.lab.code)}</h2>
          <p>Choose the physical size, review the sample at its design density and save a private copy. Activation is a separate choice for this lab.</p>
          ${tab==="private"?btn("public","Choose a public design","zd-primary"):""}</section>`:""}
      ${tab==="public"?'<p>Each import saves a private copy with its assets. Later public edits leave your lab’s choices intact.</p>':""}
      ${items.length?`<div class="zd-rack">${tiles}</div>`:first?"":blank("No active labels","Ask a lab designer to prepare your first label.")}${tab==="public"?reviewStyles():""}<p id="no-match" hidden>No designs match this search.</p></div>`
    page.querySelectorAll("[data-label-search] .zd-stage").forEach((stage,i)=>{
        const item=items[i]
        const a=tab==="public"?item.art:(snapshotOf(item,item.active)||item.versions[0]).art
        if(a.mode==="visual")stage.append(canvas(a,false,Math.min(90,120*a.width/a.height)+"px","90%"))
        else{
            const code=document.createElement("code")
            code.textContent=a.source.slice(0,105)
            stage.append(code)
        }
    })
    $("design-search").oninput=e=>{
        const query=e.target.value.trim().toLowerCase()
        const cards=[...page.querySelectorAll("[data-label-search]")]
        for(const card of cards)card.hidden=!card.dataset.labelSearch.includes(query)
        $("no-match").hidden=!cards.length||cards.some(card=>!card.hidden)
    }
}
function canvas(a,editable=false,width="100%",max="100%"){
    const wrap=document.createElement("div")
    wrap.className="zd-label"
    Object.assign(wrap.style,{width,maxWidth:max,aspectRatio:a.width+"/"+a.height})
    function add(parent,name,attrs){
        const node=document.createElementNS("http://www.w3.org/2000/svg",name)
        for(const [key,value] of Object.entries(attrs))node.setAttribute(key,value)
        parent.append(node)
        return node
    }
    const svg=add(wrap,"svg",{viewBox:"0 0 "+a.width+" "+a.height,role:"img","aria-label":a.name+" layout"})
    const id="bars-"+crypto.randomUUID()
    const pattern=add(add(svg,"defs",{}),"pattern",{id,width:3,height:1,patternUnits:"userSpaceOnUse"})
    add(pattern,"path",{fill:"#141920",d:"M0 0h.35v1H0zM.6 0h.55v1H.6zM1.42 0h.18v1h-.18zM1.9 0h.28v1h-.28zM2.35 0h.47v1h-.47z"})
    a.items.forEach((o,i)=>{
        const g=add(svg,"g",{transform:"translate("+o.x+","+o.y+")"})
        if(editable)g.dataset.item=i
        const {w,h}=o
        const size={width:w,height:h}
        if(o.kind==="box"||o.kind==="line"){
            add(g,"rect",{...size,fill:o.kind==="line"?"#171b22":"none",stroke:"#171b22","stroke-width":0.2})
        }else if(o.kind==="text"){
            const label=add(g,"text",{x:0,y:h*.82,"font-size":h,"font-family":"Arial,sans-serif",fill:"#111"})
            label.textContent=o.text.replace(/\{(\w+)\}/g,(key,name)=>a.samples[name]||key)
        }else if(o.kind==="image"&&o.image.startsWith("data:image/png;base64,")){
            add(g,"image",{...size,href:o.image,preserveAspectRatio:"none"})
        }else if(o.kind==="barcode"){
            add(g,"rect",{...size,fill:"url(#"+id+")"})
        }else{
            add(g,"rect",{...size,fill:"#eef1f7"})
            add(g,"text",{x:w/2,y:h*.6,"text-anchor":"middle","font-size":Math.min(h,w)*.33,fill:"#22304b"}).textContent="QR"
        }
        add(g,"rect",{...size,class:editable&&i===selected?"selected":"",fill:"transparent"})
    })
    return wrap
}

function drawStage(){
    const caption=document.createElement("small")
    caption.textContent=dims(art)+" · Layout guide · Preview to render codes"
    $("stage").replaceChildren(canvas(art,true,Math.round(zoom*94)+"%","none"),caption)
}

function inputField(id,label,value,properties={}){
    const row=document.createElement("label")
    row.textContent=label
    const input=document.createElement("input")
    Object.assign(input,{id,name:id,...properties,value})
    row.append(input)
    return row
}

function renderInspector(){
    const panel=$("inspector")
    const obj=art.items[selected]
    const heading=document.createElement("h2")
    heading.textContent=obj?obj.kind+" · mm":"Properties"
    panel.replaceChildren(heading)
    if(obj){
        const pair=document.createElement("div")
        pair.className="zd-pair"
        for(const [key,label] of Object.entries({x:"Left",y:"Top",w:"Width",h:"Height"})){
            pair.append(inputField("prop-"+key,label,obj[key],{type:"number",step:0.1,min:["w","h"].includes(key)?0.1:0}))
        }
        panel.append(pair)
        if(["text","barcode","qr"].includes(obj.kind))panel.append(inputField("prop-text","Content or {field}",obj.text))
        for(const actions of [[["left","Left"],["center","Center"],["right","Right"]],[["clone","Duplicate"],["delete","Remove"]]]){
            const row=document.createElement("div")
            row.className="zd-layer"
            row.innerHTML=actions.map(([cmd,label])=>btn(cmd,label)).join("")
            panel.append(row)
        }
    }else panel.insertAdjacentHTML("beforeend","<p>Select an object to edit.</p>")
    const keys=sampleKeys(art)
    if(keys.length)panel.insertAdjacentHTML("beforeend","<h2>Sample values</h2>")
    for(const key of keys)panel.append(inputField("data-"+key,key,art.samples[key]??""))
    panel.insertAdjacentHTML("beforeend","<p>Use braces for named fields. Sample values stay in this design.</p>")
}

function drawEditor(){
    const visual=art.mode==="visual"
    page.innerHTML=title("","",
      btn("close","Library")+btn("duplicate","Copy to size")+btn("preview","Preview")+btn("save","Save version","zd-primary"))+
      `<div class="zd-panel zd-edit"><aside>
      <h2>Design</h2>${field("name","Name","","text",base?"readonly":"")}
      <div class="zd-pair">${field("width","Width · mm",art.width,"number",'step=".01" min=".1" '+(base?"readonly":""))}${field("height","Height · mm",art.height,"number",'step=".01" min=".1" '+(base?"readonly":""))}</div>
      ${picker("density","Printhead",[[8,"8 dots/mm"],[12,"12 dots/mm"],[24,"24 dots/mm"]],art.density)}
      ${visual?`<h2>Add an object</h2><div class="zd-layer">${["Text","Barcode","QR","Box","Line","Image"].map(k=>btn("insert:"+k.toLowerCase(),k)).join("")}</div>
      <input hidden id="asset" type="file" accept="image/png">
      <h2>Layers</h2><div class="zd-layer">${art.items.map((o,i)=>btn("select:"+i,`${i+1} · ${o.kind}`,selected===i?"blue":"")).join("")}</div>`:"<p>Fixed dot positions. The selected printhead must match the printer.</p>"}
      </aside><section class="zd-canvas"><div class="zd-tools"><div class="zd-actions">${btn("undo","Undo","",!past.length)}${btn("redo","Redo","",!future.length)}</div>
      <div class="zd-actions">${visual?btn("out","−")+btn("in","+")+btn("source","ZPL source"):btn("preview","Render ZPL")+(art.layout?btn("visual","Visual layout"):"")}</div></div>
      ${visual?'<div class="zd-stage" id="stage"></div>':
      `<div class="zd-code"><b>Advanced ZPL</b><textarea rows="19" id="source" spellcheck="false" aria-label="ZPL source"></textarea>
      <p>Source is preserved verbatim. Unsupported commands remain in the job. The preview can show only supported commands.</p></div>`}
      </section><aside id="inspector"></aside></div>`
    page.querySelector(".zd-title h1").textContent=art.name||"New label"
    page.querySelector(".zd-title p").textContent=dims(art)+" · "+art.density+" dots/mm · "+(base?"Editing a private copy":"New draft")
    $("name").value=art.name
    renderInspector()
    if(!visual)$("source").value=art.source
    if(visual){
        drawStage()
        $("stage").onpointerdown=e=>{
            const svg=$("stage").querySelector("svg")
            const element=e.target.closest("[data-item]")
            if(!element)return
            e.preventDefault()
            selected=Number(element.dataset.item)
            const o=art.items[selected],x=o.x,y=o.y
            const point=e=>new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse())
            const start=point(e)
            let moved=false
            svg.setPointerCapture(e.pointerId)
            svg.onpointermove=move=>{
                const p=point(move)
                if(!moved){preserve();moved=true}
                o.x=round(Math.max(0,Math.min(art.width-o.w,x+p.x-start.x)))
                o.y=round(Math.max(0,Math.min(art.height-o.h,y+p.y-start.y)))
                element.setAttribute("transform",`translate(${o.x},${o.y})`)
                renderInspector()
            }
            svg.onpointerup=svg.onpointercancel=()=>drawEditor()
        }
        $("asset").onchange=e=>{
            const file=e.target.files[0]
            if(!file)return
            const reader=new FileReader()
            reader.onload=()=>insert("image",reader.result)
            reader.readAsDataURL(file)
        }
    }
}
function insert(kind,image=""){
    preserve()
    const h=Math.min(art.height,kind==="line"?.3:kind==="text"?3.5:9)
    const w=Math.min(art.width,kind==="qr"?h:kind==="image"?11:24)
    const text=kind==="text"?"Label":["qr","barcode"].includes(kind)?"{uid_barcode}":""
    if(text.includes("{"))art.samples.uid_barcode??="SAMPLE42"
    art.items.push({kind,x:round((art.width-w)/2),y:round((art.height-h)/2),w,h,text,image})
    selected=art.items.length-1;drawEditor()
}
function history(index){
    const design=catalog.designs[index]
    page.innerHTML=title(design.name,`Private library · ${design.home} · ${dims(design.versions[0].art)}`,
        btn("private","Library")+(allowed("share")&&design.home===state.lab.code&&siblings().length?btn("share:"+index,"Lab access"):""))+
        `<div class="zd-stack">${design.versions.map((v,i)=>`<article class="zd-panel zd-pad zd-tools"><div class="zd-stack">
        <div class="zd-row"><h2>Version ${v.number}</h2>${design.active===v.id?tag("Active in "+state.lab.code,"good"):""}</div>
        <small>${time(v.at)} · ${v.art.mode==="visual"?"Visual design":"ZPL source"} · ${esc(v.id)}</small>
        ${v.origin?`<small>Imported from ${esc(v.origin.key||v.origin.name)} · revision ${esc(v.origin.revision)}</small>`:""}</div>
        <div class="zd-actions">${allowed("design")?btn("rev:"+index+":"+i,"Edit copy")+btn("offer:"+index+":"+i,"Contribute"):""}
        ${allowed("activate")&&design.active!==v.id?btn("activate:"+index+":"+i,"Activate here","zd-primary"):""}</div></article>`).join("")}</div>`
}
function artwork(){
    const {layout,...value}=art
    return value
}
function returnToLayout(){
    // Only edits to a generated field's origin and data can round-trip losslessly.
    const {source,items,density}=art.layout
    const origin=/^\^FO(\d+),(\d+)$/
    const original=source.split("\n"), current=art.source.split("\n")
    const unsupported=()=>{throw Error("Keep this draft in ZPL. Only generated positions and field text can return to the canvas.")}
    if(original.length!==current.length||art.density!==density)unsupported()
    const layers=structuredClone(items)
    for(let i=0;i<current.length;i++){
        if(original[i]===current[i])continue
        const layer=layers[Math.floor((i-2)/2)]
        if(!layer)unsupported()
        if(origin.test(original[i])&&origin.test(current[i])){
            const [,x,y]=current[i].match(origin)
            layer.x=Number(x)/density
            layer.y=Number(y)/density
        }else if(original[i].includes("^FD")&&["text","barcode","qr"].includes(layer.kind)){
            const prefix=original[i].split("^FD")[0]+"^FD"+(layer.kind==="qr"?"LA,":"")
            if(!current[i].startsWith(prefix)||!current[i].endsWith("^FS"))unsupported()
            const value=current[i].slice(prefix.length,-3)
            if(/[\^~\r\n]/.test(value))unsupported()
            layer.text=value
        }else unsupported()
    }
    preserve()
    art={...artwork(),source:"",items:layers,mode:"visual"}
    selected=0
    drawEditor()
}
function editChange(target){
    if(!art||!target.id)return
    if(target.id==="source"||target.id==="asset")return
    if(target.id==="name"){
        preserve();art.name=target.value
    }else if(["width","height","density"].includes(target.id)){
        preserve();art[target.id]=Number(target.value)
    }else if(target.id==="prop-text"){
        preserve();art.items[selected].text=target.value
    }else if(["prop-x","prop-y","prop-w","prop-h"].includes(target.id)){
        preserve();art.items[selected][target.id.slice(5)]=Number(target.value)
    }else if(target.id.startsWith("data-")){
        preserve();art.samples[target.id.slice(5)]=target.value
    }else return
    page.querySelector(".zd-title h1").textContent=art.name||"New label"
    page.querySelector(".zd-title p").textContent=dims(art)+" · "+art.density+" dots/mm · Editing"
    page.querySelector('[data-act="undo"]').disabled=false
    page.querySelector('[data-act="redo"]').disabled=true
    if($("stage"))drawStage()
    if(target.id==="prop-text")renderInspector()
}
async function designAction(value){
    const [cmd,idx,sub]=value.split(":"),n=Number(idx),design=catalog.designs[n],entry=Object.values(catalog.public)[n]
    const version=design?.versions[Number(sub)]
    const obj=art?.items[selected]
    if(["private","public","close"].includes(cmd)){
        if(draftChanged&&!await dialog("Discard unsaved changes?","<p>Your saved versions will stay intact.</p>","Discard"))return
        draftChanged=false;art=null;tab=cmd==="public"?"public":"private";overview();return
    }
    if(cmd==="new")return openEditor({name:"Untitled",width:50.8,height:25.4,density:8,mode:"visual",items:[],source:"",samples:{}})
    if(cmd==="open")return tab==="public"?openEditor(entry.art):openEditor(design.versions[0].art,design.versions[0].id)
    if(cmd==="rev")return openEditor(version.art,design.versions[0].id)
    if(cmd==="history")return history(n)
    if(cmd==="activate"){
        if(!await dialog(`Activate version ${version.number}?`,`<p>${esc(state.lab.code)} will use ${esc(design.name)} v${version.number}. Other labs keep their own choices.</p>`,"Activate"))return
        await request(`/labels/${version.id}/activate`,{});catalog=await library();history(catalog.designs.findIndex(x=>x.id===design.id));return
    }
    if(cmd==="share"){
        const answer=await dialog("Design access",picker("recipient","Lab",siblings())+picker("action","Access",[["yes","Share version history"],["no","Stop sharing"]]))
        if(!answer)return
        await request(`/labels/${design.id}/share`,{recipient:answer.recipient,enabled:answer.action==="yes"})
        return note("Design access updated")
    }
    if(cmd==="offer"){
        const data=structuredClone(version.art)
        data.samples=Object.fromEntries(sampleKeys(data).map(k=>[k,"EXAMPLE"]))
        const content=JSON.stringify({art:data},null,2)
        const agreed=await dialog("Review contribution",`<p>Inspect the complete source and embedded images for private content before sharing. This downloads a file only.</p><pre>${esc(content)}</pre>
          <label><input type="checkbox" required>I reviewed the data, artwork and rights to contribute.</label>`,"Download JSON")
        if(!agreed)return
        const link=document.createElement("a")
        link.href=URL.createObjectURL(new Blob([content],{type:"application/json"}));link.download="label-contribution.json"
        link.click();URL.revokeObjectURL(link.href);return
    }
    if(cmd==="import"){
        const prior=catalog.designs.find(d=>d.name===entry.art.name)?.versions[0]
        const preview=await request("/preview",entry.art)
        const assets=entry.art.items.filter(i=>i.kind==="image").length
        const answer=await dialog("Import "+entry.art.name,
            `<div class="zd-stage"><img alt="Sample label" src="data:image/png;base64,${preview.image}"></div>
            <p>${esc(dims(entry.art))} · ${entry.art.density} dots/mm · ${assets} embedded images</p>
            <p>Public revision ${entry.revision} · ${esc(entry.license)}. This private copy stays fixed when the public library changes.</p>
            ${preview.warnings.length?`<p class="zd-banner pending">${esc(preview.warnings.join(" · "))}</p>`:""}
            <details><summary>Sample ZPL</summary><pre>${esc(preview.source)}</pre></details>`+
            (prior?`<details><summary>Compare private v${prior.number} with public r${entry.revision}</summary><b>Private</b><pre>${esc(JSON.stringify(prior.art,null,2))}</pre><b>Public</b><pre>${esc(JSON.stringify(entry.art,null,2))}</pre></details>`:"")+
            (allowed("activate")?`<label><input name="active" type="checkbox" ${allowed("design")?"":"required"}>Activate in ${esc(state.lab.code)} only</label>`:"<p>Your copy will be saved as a draft for a lab activator.</p>"),
            "Save private copy")
        if(!answer)return
        const result=await request("/labels/import",{key:Object.keys(catalog.public)[n],revision:entry.revision,previous:prior?.id||null,activate:!!answer.active})
        const status=result.active?"activated in "+state.lab.code:"saved as draft. Open Versions to activate it"
        note(entry.art.name+" v"+result.number+" · "+status)
    }else if(cmd==="migrate"){
        const report=await request("/migration")
        const route=key=>key?esc(report.routes[key]?.status??"Missing source"):"Unassigned"
        const defaults=report.printers.map(p=>`<tr><td>${esc(p.printer)}</td><td>${esc(p.default||"—")}</td><td>${route(p.default)}</td></tr>`).join("")
        const routes=Object.entries(report.routes).map(([key,row])=>`<tr><td>${esc(key)}</td><td>${esc(row.source)}</td><td>${route(key)}</td></tr>`).join("")
        const choice=await dialog("Move labels into "+state.lab.code,
            "<p>Review each printer default before switching libraries. Active versions still need review for the intended stock.</p>"+
            table(["Printer","Default","Version"],defaults)+
            "<details><summary>All names and profiles</summary>"+table(["Name","Source","Version"],routes)+"</details>"+
            picker("name","Source template",report.templates.map(t=>[t.name,t.name+" · r"+t.revision+" · "+report.routes[t.name].status])),"Review source")
        if(!choice)return
        const t=report.templates.find(t=>t.name===choice.name)
        if(t.shadowed)throw Error("A profile with this name points to another source. Resolve that conflict first.")
        if(t.unresolved.length)throw Error("Resolve external resources with the template owner before import · "+t.unresolved.join(", "))
        const refs=report.printers.filter(p=>p.default&&report.routes[p.default].source===t.name)
        const answer=await dialog("Import "+t.name,
            `<p>Names to preserve · ${[t.name,...Object.keys(t.profiles)].map(esc).join(", ")}</p>
             <p>Default on · ${refs.map(p=>esc(p.printer)).join(", ")||"No printers"}</p>`+
            field("destination","Private design name",t.name,"text","required")+
            field("width","Artwork width in mm","","number","step=any required")+
            field("height","Artwork height in mm","","number","step=any required")+
            picker("density","Source dots/mm",[["","Choose a printhead"],8,12,24])+
            t.graphics.map((g,i)=>field("graphic"+i,"Original PNG for "+g,"","file",'required accept="image/png"')).join("")+
            "<p>Save an inactive version. Named jobs and printer assignments stay as they are.</p>","Save private copy")
        if(!answer)return
        if(!answer.density)throw Error("Choose the original printhead density.")
        const graphics=Object.create(null)
        for(const [i,key] of t.graphics.entries()){
            graphics[key]=await new Promise((resolve,reject)=>{
                const reader=new FileReader()
                reader.onload=()=>resolve(reader.result)
                reader.onerror=()=>reject(reader.error)
                reader.readAsDataURL(answer["graphic"+i])
            })
        }
        const prior=catalog.designs.find(d=>d.name===answer.destination)?.versions[0]
        if(prior&&!await dialog("Add a version to "+answer.destination+"?","<p>The current version will remain in history. Existing activations stay unchanged.</p>","Add version"))return
        await request("/migrate",{name:t.name,revision:t.revision,destination:answer.destination,
            profiles:t.profiles,width:Number(answer.width),height:Number(answer.height),density:Number(answer.density),
            graphics,previous:prior?.id||null})
        note("Private version saved. Activate it in this lab after review.")
    }else if(cmd==="save"){
        await request("/labels",{art:artwork(),previous:base});note("Private version saved. Activation is separate.")
    }else if(cmd==="visual"){
        return returnToLayout()
    }else if(cmd==="source"&&!art.items.length){
        preserve()
        art.mode="zpl"
        art.source="^XA\n\n^XZ"
        drawEditor()
        $("source").focus()
        $("source").setSelectionRange(4,4)
        return
    }else if(cmd==="source"||cmd==="preview"){
        const normalized={...artwork(),samples:Object.fromEntries(sampleKeys(art).map(k=>[k,art.samples[k]||"EXAMPLE"]))}
        const out=await request("/preview",normalized)
        if(cmd==="preview"){
            await dialog("Print preview",`<img style="width:100%;height:auto" src="data:image/png;base64,${out.image}" alt="ZPL preview">
              <small>${dims(art)} · ${art.density} dots/mm · Illustrative rendering</small>
              <p>${esc(out.warnings.join(" · "))}</p>
              <a class="zd-button" href="data:image/png;base64,${out.image}" download="label-preview.png">Download PNG</a>
              <details><summary>Generated source</summary><pre>${esc(out.source)}</pre></details>`,"Done")
        }else{
            const res=await dialog("Edit as ZPL",`<p>Convert this draft to fixed dots. Undo returns to the visual layout. Any manual commands stay verbatim.</p><pre>${esc(out.source)}</pre>`,"Edit source")
            if(res){preserve();art.layout={source:out.source,items:art.items,density:art.density};art.source=out.source;art.mode="zpl";art.items=[];selected=-1;drawEditor()}
        }
        return
    }else if(cmd==="duplicate"){
        const fields=document.createDocumentFragment()
        const mm={type:"number",step:0.01,min:0.1,required:true}
        fields.append(inputField("newName","New name",art.name+" copy",{required:true}),
            inputField("w","Width mm",art.width,mm),inputField("h","Height mm",art.height,mm))
        const data=await dialog("Separate design",fields,"Copy")
        if(data)openEditor({...art,name:data.newName,width:Number(data.w),height:Number(data.h)})
        return
    }else if(cmd==="insert"){
        if(idx==="image")$("asset").click()
        else insert(idx)
        return
    }else{
        if(cmd==="undo"){future.push(art);art=past.pop();selected=-1}
        if(cmd==="redo"){past.push(art);art=future.pop();selected=-1}
        if(cmd==="in"||cmd==="out")zoom=Math.min(3,Math.max(.35,zoom+(cmd==="in"?.15:-.15)))
        if(cmd==="select")selected=n
        if(["left","right","center","delete","clone"].includes(cmd)){
            preserve()
            if(cmd==="delete"){art.items.splice(selected,1);selected=-1}
            else if(cmd==="clone"){art.items.push(structuredClone(obj));selected=art.items.length-1}
            else obj.x=round(cmd==="left"?0:cmd==="right"?art.width-obj.w:(art.width-obj.w)/2)
        }
        drawEditor()
        return
    }
    draftChanged=false;art=null;tab="private";catalog=await library();overview()
}
async function labels(){
    catalog=await library()
    if(!catalog.designs.length&&(allowed("design")||allowed("activate")))tab="public"
    page.addEventListener("click",e=>{
        const b=e.target.closest("[data-act]")
        if(b)run(()=>designAction(b.dataset.act),b)
    })
    page.addEventListener("change",e=>editChange(e.target))
    page.addEventListener("input",e=>{
        if(e.target.id==="source"){
            const prior=sampleKeys(art).join()
            preserve()
            art.source=e.target.value
            page.querySelector('[data-act="undo"]').disabled=false
            page.querySelector('[data-act="redo"]').disabled=true
            if(sampleKeys(art).join()!==prior)renderInspector()
        }
    })
    window.addEventListener("beforeunload",e=>{if(draftChanged){e.preventDefault();e.returnValue=""}})
    overview()
}
export {labels}
async function printDesk(){
    const operation=zebraOperation("/print/"+state.lab.code)
    function receipt(id,message,ok=false){
        return '<div class="zd-stack"><h2>'+esc(message)+'</h2>'+tag(ok?"Submitted":"Review",ok?"good":"pending")+
            '<code>'+esc(id)+'</code><a href="/api/v1/print/jobs/'+encodeURIComponent(id)+'">Open receipt</a>'+
            '<a href="/jobs?lab='+encodeURIComponent(state.lab.code)+'">View lab jobs</a>'+
            (operation.current()?btn("reviewed","Reviewed · Start a separate job"):"")+'</div>'
    }
    if(operation.current()){
        page.innerHTML=title("Review previous print","Check the receipt and the printer before requesting another label.")+
            '<div class="zd-panel zd-pad">'+receipt(operation.current(),"Previous dispatch needs review")+'</div>'
        page.querySelector('[data-act="reviewed"]').onclick=()=>{
            operation.finish(operation.current(),"reviewed")
            location.reload()
        }
        return
    }
    const [data,registry]=await Promise.all([library(),request("")])
    const active=data.designs.filter(d=>d.active).map(d=>({name:d.name,v:snapshotOf(d,d.active)}))
    const labels=state.lab.library==="existing"?data.existing.map(name=>({name})):active
    const printers=registry.printers.filter(p=>p.status==="active"&&p.serial&&p.state!=="Identity conflict")
    if(!allowed("print")||(!labels.length&&!allowed("raw"))||!printers.length){
        page.innerHTML=blank("Printing unavailable",!allowed("print")?"This lab requires print permission.":!printers.length?"Activate a verified printer first.":"Activate a label for this lab first.")
        return
    }
    const choices=labels.map(l=>[l.name,l.v?`${l.name} · v${l.v.number} · ${dims(l.v.art)}`:l.name])
    if(allowed("raw"))choices.push(["","One-off ZPL"])
    if(param.has("printer_euid")&&!printers.some(r=>r.id===param.get("printer_euid"))){
        page.innerHTML=blank("Printer unavailable","The requested printer is no longer active or shared with this lab.",'<a class="zd-button" href="/printers">Choose a printer</a>')
        return
    }
    if(param.has("label_zpl_style")&&!labels.some(l=>l.name===param.get("label_zpl_style"))){
        page.innerHTML=blank("Label unavailable","The requested design is unavailable in this lab.",'<a class="zd-button" href="/templates">Choose a label</a>')
        return
    }
    page.innerHTML=title("Print labels","Preview the selected version on an active printer before sending.")+
        `<div class="zd-pair"><div class="zd-panel zd-pad zd-stack"><h2>Job details</h2>
        ${picker("target","Printer",printers.map(r=>[r.id,`${r.name} · ${r.model} · ${r.state}`]),param.get("printer_euid"))}
        <p id="fit"></p>${picker("label","Label",choices,param.get("label_zpl_style"))}
        <div id="inputs" class="zd-stack"></div>${field("copies","Copies",1,"number","min=1 max=100 required")}
        <div class="zd-actions">${btn("proof","Preview job","zd-primary")}${btn("send","Send to printer","",true)}</div>
        </div><div class="zd-panel zd-pad zd-stack"><h2>Print preview</h2><div id="proof-box"></div></div></div>`
    const proofButton=page.querySelector('button[data-act="proof"]')
    const sendButton=page.querySelector('button[data-act="send"]')
    let pending=null
    function reset(){
        sendButton.disabled=true
        pending=null
        if(operation.current())return
        $("proof-box").innerHTML=blank("Preview required","Review the printer, label and fields on the left.")
        const p=printers.find(p=>p.id===$("target").value)
        $("fit").textContent=`${p.home} · ${p.density||"?"} dots/mm · ${p.media.reported_length_mm??"Unknown"} mm feed · ${age(p.observed_at)}`
    }
    function choose(){
        const choice=labels.find(l=>l.name===$("label").value)
        const fields=choice?.v?sampleKeys(choice.v.art):["uid_barcode","alt_a","alt_b","alt_c","alt_d","alt_e","alt_f"]
        $("inputs").innerHTML=choice?fields.map(k=>field("input-"+k,k,"")).join(""):'<label>One-off ZPL<textarea id="raw" rows="6"></textarea></label>'
        reset()
    }
    choose()
    page.oninput=reset
    $("label").onchange=choose
    function payload(){
        const values=Object.fromEntries([...$("inputs").querySelectorAll("input")].map(el=>[el.id.slice(6),el.value]))
        return {lab:state.lab.code,printer_euid:$("target").value,copies:Number($("copies").value),values,
            label_zpl_style:$("label").value||null,zpl_content:$("raw")?.value||null}
    }
    $("proof-box").setAttribute("aria-live","polite")
    page.addEventListener("click",e=>{
        const b=e.target.closest("[data-act]")
        if(!b)return
        run(async()=>{
            if(b.dataset.act==="reviewed"){
                operation.finish(operation.current(),"reviewed")
                proofButton.disabled=false
                reset()
            }else if(b.dataset.act==="proof"){
                reset()
                const job=payload()
                if(!job.zpl_content&&!job.label_zpl_style)throw Error("Enter ZPL before previewing.")
                const preview=await api("/api/v1/print/resolve",job)
                const v=preview.version
                const device=printers.find(p=>p.id===job.printer_euid)
                let picture="",limitations=""
                if(v){
                    const image=await request("/preview",{name:"Preview",width:v.width,height:v.height,density:v.density,mode:"zpl",source:preview.zpl_content})
                    limitations=image.warnings.join(" · ")
                    picture=`<div class="zd-stage"><img src="data:image/png;base64,${image.image}" alt="Rendered job"></div>`
                }
                if(JSON.stringify(payload())!==JSON.stringify(job))return
                const warning=/\^(LL|PW)/.test(preview.zpl_content)?"Source overrides printer geometry. ":""
                $("proof-box").innerHTML=`<div class="zd-stack">${picture}<h2>${esc(preview.template_name||"One-off")} ${v?"· v"+v.number:""}</h2>
                  <p>${esc(device.name)} · ${job.copies} copies ${v?"· "+dims(v):""}</p>
                  <div class="zd-banner ${warning?"pending":"blue"}">${warning}Review exact source for commands outside the renderer. ${esc(limitations)}</div>
                  <pre>${esc(preview.zpl_content)}</pre></div>`
                const {printer_euid,printer_ip,version,zpl_content,copies}=preview
                pending={...job,preview:{printer_euid,printer_ip,version,zpl_content,copies}}
                sendButton.disabled=false
            }else if(b.dataset.act==="send"&&pending){
                const job={...pending,request_id:operation.begin()}
                pending=null
                proofButton.disabled=true
                $("proof-box").textContent="Sending…"
                let message,ok=false
                try{
                    const result=await api("/api/v1/print",job)
                    operation.finish(job.request_id,result.status)
                    ok=result.status==="submitted"
                    message={submitted:"Sent to printer",dispatch_unknown:"Delivery uncertain · Inspect the printer before resending",not_sent:"Not sent",dispatch_pending:"Pending"}[result.status]||result.status
                }catch(error){message=error.message+" · Check Jobs before resending."}
                proofButton.disabled=!!operation.current()
                $("proof-box").innerHTML=receipt(job.request_id,message,ok)
            }
        },b).finally(()=>{sendButton.disabled=!pending})
    })
}
export {printDesk}
