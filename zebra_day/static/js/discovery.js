import { $,root,page,esc,options,btn,field,picker,title,blank,tag,table,time,age,state,allowed,siblings,api,request,run,dialog,note,announce,fail } from "./workbench.js"
const models=["ZD421","ZT230","GK420t","ZD621"]
const faults=[["ready","Ready"],["silent","Silent"],["paper_out","Media out"],["ribbon_out","Ribbon out"],["head_up","Head open"],["paused","Paused"],["buffer_full","Buffer full"],["web_only","HTTP only"]]
const scenarios=[["mixed","Mixed fleet"],["single","One printer"],["seven","Seven printers"],["silent","All silent"],["duplicate","Duplicate serial"],["unsupported","Unsupported metadata"],["occupied","Reused address"]]
let selectedGroups=[]
let sandbox=false,session=null,sessions=[],scenario="mixed",profiles=[],report=null,registered=[],scanning=false
const key=()=>`zebra.sim.${state.lab.code}`
const rpc=(action,extra={})=>request("/simulation",{action,session:session?.session||"",...extra})
function preset(){
    const n=scenario==="single"?1:scenario==="seven"?7:3
    profiles=Array.from({length:n},(_,i)=>({model:models[i%4],density:i%4===1?12:8,length:160,width:400,tracking:"GAP/NOTCH",
        state:scenario==="silent"||scenario==="mixed"&&i===2?"silent":i===1&&scenario==="mixed"?"paper_out":"ready"}))
}
async function reopen(id){
    session=await rpc("status",{session:id})
    sessionStorage.setItem(key(),id)
}
function draw(){
    const tabs=`<div class="zd-tabs"><button data-act="live" aria-pressed="${!sandbox}">Live network</button><button data-act="sim" aria-pressed="${sandbox}">Simulated printers</button></div>`
    const live=state.lab
    const description=sandbox?"Virtual printers run in memory. Stopping a session or restarting the worker clears its devices, settings and captures.":"Only the configured targets for this lab will be checked."
    $("mode").innerHTML=sandbox?tag("Simulation","pending"):tag("Live registry","blue")
    let actions=title("Discovery",description,tabs)
    if(!sandbox){
        const groupOptions=live.groups.map(({name,targets})=>
            `<label class="zd-row"><input type="checkbox" data-network value="${esc(name)}"
                ${selectedGroups.includes(name)?"checked":""} ${scanning?"disabled":""}> ${esc(name)} · ${targets}</label>`).join("")
        const actionLabel=selectedGroups.length?"Scan selected networks":"Scan all approved targets"
        page.innerHTML=actions+`<div class="zd-stack"><div class="zd-panel zd-pad zd-stack">
            <div class="zd-tools"><div><h2>${esc(live.code)} · ${live.targets} approved targets</h2>
            <p>New verified printers become drafts automatically.</p></div>
            ${btn("scan",scanning?"Scanning…":actionLabel,"zd-primary",!allowed("manage")||!live.targets||scanning)}</div>
            ${groupOptions?`<div class="zd-row">${groupOptions}</div><small>Leave all groups unchecked to scan every approved address. Overlapping addresses are checked once.</small>`:""}
            </div>${results(report,registered)}</div>`
        for(const el of page.querySelectorAll("[data-network]"))el.onchange=()=>{
            selectedGroups=Array.from(page.querySelectorAll("[data-network]:checked"),node=>node.value)
            report=null
            draw()
        }
        return
    }
    if(!allowed("simulate")||!live.simulator){
        page.innerHTML=actions+blank("Simulation unavailable",allowed("simulate")?"Connect a dedicated simulation worker in this deployment.":"Your lab administrator can grant simulation access.")
        return
    }
    if(!session){
        const resume=sessions.map((s,i)=>`<div class="zd-row"><b>Session ${esc(s.session.slice(0,8))}</b><small>${s.devices} devices</small><span class="zd-spacer"></span>${s.can_reopen===true?btn("open:"+i,"Reopen"):"<small>Another operator’s session</small>"}${btn("end:"+i,"Stop")}</div>`).join("")
        page.innerHTML=actions+`<div class="zd-stack">${resume?`<div class="zd-panel zd-pad zd-stack">${resume}</div>`:""}
        <div class="zd-panel"><div class="zd-tools">${picker("scenario","Scenario",scenarios,scenario)}<div class="zd-actions">${btn("add","Add printer")}${btn("start","Start printers","zd-primary",!profiles.length)}</div></div>
        ${table(["Printer","Head density","State","Feed length",""],profiles.map((p,i)=>`<tr><td><b>${p.model}</b></td><td>${p.density} dots/mm</td><td>${esc(faults.find(x=>x[0]===p.state)[1])}</td><td>${p.length} dots</td><td><div class="zd-actions">${btn("configure:"+i,"Edit")}${btn("remove:"+i,"Remove","zd-plain")}</div></td></tr>`).join(""))}
        <div class="zd-foot"><small>Start opens private listeners. Scan creates drafts for this session only. No TapDB records, printer EUIDs or physical jobs are created.</small></div></div></div>`
        $("scenario").onchange=e=>{scenario=e.target.value;preset();draw()}
        return
    }
    const equipment=session.devices.map(({address,profile:p,observation,handle},i)=>{
        const signal=faults.find(([k])=>p[k])||faults[0]
        return `<tr><td><b>${esc(p.model)}</b><small>${esc(p.serial)} · ${p.dots_per_mm} dots/mm</small></td><td><code>${esc(address)}</code><small>${esc(p.tracking)} · ${p.length} dots</small></td>
            <td>${tag(signal[1],signal[0]==="ready"?"good":"pending")}<small>${observation?esc(observation.media.reported_length_mm)+" mm · "+age(observation.observed_at):"No reading"}</small></td>
            <td><code>${esc(handle===null?"Unidentified":handle)}</code></td>
            <td><code>${esc(p.zebra_euid===null?"Unavailable":p.zebra_euid||"Empty")}</code></td>
            <td><div class="zd-actions">${btn("configure:"+i,"Edit")}${btn("move:"+i,"Move IP")}${btn("more:"+i,"Actions","zd-plain")}</div></td></tr>`
    }).join("")
    page.innerHTML=actions+`<div class="zd-stack"><div class="zd-panel"><div class="zd-tools"><div><h2>Simulation · ${esc(session.session.slice(0,8))}</h2><p>Device handles work only in this session. No TapDB records, printer EUIDs or physical jobs are created.</p></div>
        <div class="zd-actions">${btn("stop","Stop session")}${scanning?btn("cancel","Cancel scan"):btn("scan",session.report?"Scan again":"Scan","zd-primary")}</div></div>
        ${table(["Virtual printer","Address","Device state","Session handle","P2 marker",""],equipment)}</div>${results(session.report,session.printers)}
        ${session.captures.length?`<section class="zd-panel zd-pad zd-stack"><h2>Session captures</h2>${session.captures.map(c=>`<details><summary>${esc(c.name)} ${c.revision?(c.private?"· private v":"· public r")+esc(c.revision):""} · Handle ${esc(c.device)}</summary><pre>${esc(c.label)}</pre></details>`).join("")}</section>`:""}</div>`
}
function results(summary,entries){
    const outcomes=summary?.results||[]
    const rows=outcomes.map(r=>`<tr><td>${esc(r.model||"Unknown")}<small>${esc(r.serial||"No serial")}</small></td><td>${esc(r.ip_address)}<small>${esc(r.groups?.join(", ")||"")}</small></td><td>${tag(r.outcome.replaceAll("_"," "),r.outcome==="conflict"||r.outcome==="save_failed"?"alert":"blue")}</td><td>${esc(r.reason||r.euid||"")}</td></tr>`).join("")
    const excluded=new Set(outcomes.filter(x=>["conflict","review","save_failed"].includes(x.outcome)).map(x=>x.ip_address))
    const verified=new Set(outcomes.filter(r=>["draft","known","moved"].includes(r.outcome)).map(r=>r.euid))
    const drafts=entries.filter(r=>(!sandbox||verified.has(r.euid))&&r.status==="draft"&&r.state!=="Identity conflict"&&!r.device_manifest?.identity_review&&!excluded.has(r.address||r.ip_address))
    const draftCount=outcomes.filter(x=>x.outcome==="draft").length
    const result=summary?`<div class="zd-panel"><div class="zd-tools"><h2>${summary.state==="canceled"?"Scan canceled":!summary.replied?"No printers replied":`${summary.replied} ${summary.replied===1?"reply":"replies"} · ${draftCount} new ${draftCount===1?"draft":"drafts"}`}</h2><small>${summary.checked??0} targets checked · ${esc(summary.state)}</small></div>${rows?table(["Device","Address","Outcome",sandbox?"Session handle / detail":"Record"],rows):""}</div>`:""
    const breakdown=summary?.groups?.length?'<div class="zd-panel zd-pad zd-row">'+summary.groups.map(g=>
        tag(g.name+" · "+g.replied+" of "+g.targets+" replied","blue")).join("")+"</div>":""
    return breakdown+result+`<div class="zd-panel"><div class="zd-tools"><h2>${sandbox?"Simulation · ":""}Drafts (${drafts.length})</h2>${btn("activate","Activate selected","zd-primary",!drafts.length||!sandbox&&!allowed("manage"))}</div>
    ${drafts.length?table(["Select","Serial","Display name","Room / bench"],drafts.map(r=>`<tr>
        <td><input type="checkbox" aria-label="Select ${esc(r.serial)}" data-id="${esc(r.id||r.euid)}" data-revision="${r.revision??r.record_revision}"></td>
        <td>${esc(r.serial)}</td><td><input aria-label="Name" value="${esc(r.name||r.printer_name)}"></td>
        <td><input aria-label="Location" value="${esc(r.location||r.lab_location)}"></td></tr>`).join("")):blank("No pending drafts",sandbox?"Scan to identify virtual printers. A moved device keeps its handle within this session.":"Only newly identified printers appear here. Active printers stay registered when they move.")}</div>`
}
async function configure(i){
    const p=session?.devices[i].profile||profiles[i]
    const data=await dialog("Virtual printer",`<div class="zd-pair">${picker("model","Printer",models,p.model.split(" ")[0])}
        ${picker("density","Dots/mm",[8,12],p.density||p.dots_per_mm)}
        ${picker("state","Device state",faults,p.state||faults.find(x=>p[x[0]])?.[0])}
        ${picker("tracking","Tracking",["GAP/NOTCH","MARK","CONTINUOUS"],p.tracking)}
        ${picker("method","Print method",[["THERMAL-TRANS.","Thermal transfer"],["DIRECT-THERMAL","Direct thermal"]],p.method)}
        ${picker("sensor","Sensor",["TRANSMISSIVE","REFLECTIVE"],p.sensor)}
        ${field("width","Print width (dots)",p.width,"number","min=1 required")}
        ${field("length","Feed length (dots)",p.length,"number","min=1 required")}</div>`)
    if(!data)return
    for(const n of ["density","width","length"])data[n]=Number(data[n])
    if(session)session=await rpc("change",{device:i,profiles:[data]})
    else profiles[i]=data
}
async function privateLabel(device){
    const {designs}=await request("/labels")
    const choices=designs.filter(d=>d.active)
    if(!choices.length)throw Error("Activate a private version for this lab in Labels first.")
    const selected=await dialog("Simulation · active labels",
        picker("name","Private design",choices.map(d=>[d.name,d.name+" · v"+d.versions.find(v=>v.id===d.active).number])),"Choose")
    if(!selected)return
    const design=choices.find(d=>d.name===selected.name)
    const version=design.versions.find(v=>v.id===design.active)
    const art=version.art
    const names=new Set([...([art.source,...art.items.map(item=>item.text)].join("\n")).matchAll(/\{([a-zA-Z_][a-zA-Z_0-9]*)\}/g)].map(m=>m[1]))
    const values=await dialog("Simulation · "+design.name+" v"+version.number,
        "<p>Use synthetic values only. This sends the rendered label to the isolated worker. Captures last until the session ends.</p>"+
        [...names].map((key,index)=>field("value"+index,key,art.samples[key]??"")).join(""),"Preview")
    if(!values)return
    return {device,design:design.name,density:session.devices[device].profile.dots_per_mm,
        values:Object.fromEntries([...names].map((k,i)=>[k,values["value"+i]]))}
}
async function recovery(device){
    session=await rpc("configurations",{device})
    if(!session.snapshots.length)throw Error("Capture settings for this virtual printer in the current session first.")
    const saved=await dialog("Simulation · compare settings",
        picker("snapshot","Settings captured this session",session.snapshots.map(s=>[s.configuration_euid,time(s.observed_at)+" · "+s.report_fields.tracking])),"Compare settings")
    if(!saved)return
    session=await rpc("compare",{device,...saved})
    const changes=Object.entries(session.comparison.fields)
    const rows=changes.map(([key,v])=>`<tr><td>${esc(key.replaceAll("_"," "))}</td><td>${esc(v.saved)}</td><td>${esc(v.current)}</td><td>${esc(v.can_restore?v.saved===v.current?"Unchanged":"Restore":"Read only")}</td></tr>`).join("")
    const canRestore=changes.some(([,v])=>v.can_restore&&v.current!==v.saved)
    const confirm=await dialog("Simulation · settings comparison",
        table(["Field","Session capture","Reported","Action"],rows)+"<p>Length and width are readings. Restore applies supported settings to this virtual printer for the current session only.</p>",canRestore?"Restore virtual settings":"Close")
    if(confirm&&canRestore){
        session=await rpc("restore",{device,...saved})
        note("Simulation · "+session.recovery.status+" · "+session.recovery.detail)
    }
}
async function act(value){
    const [action,index]=value.split(":"),i=Number(index)
    note()
    if(action==="live"||action==="sim"){
        if(scanning)return
        sandbox=action==="sim"
        if(sandbox){session=null;sessions=[]}
        draw()
        if(sandbox&&state.lab.simulator){
            sessions=(await rpc("list")).sessions
            const current=sessionStorage.getItem(key())
            if(sessions.some(s=>s.session===current&&s.can_reopen===true))await reopen(current)
            else if(current){
                sessionStorage.removeItem(key())
                note("The previous session is unavailable. Reopen a listed session or start a new one.")
            }
        }
    }else if(action==="open")await reopen(sessions[i].session)
    else if(action==="remove")profiles.splice(i,1)
    else if(action==="add")profiles.push({model:"ZD421",density:8,length:200,width:400,tracking:"GAP/NOTCH",state:"ready"})
    else if(action==="configure")await configure(i)
    else if(action==="start"){
        session=await rpc("start",{profiles,scenario:["duplicate","unsupported","occupied"].includes(scenario)?scenario:"custom"})
        sessionStorage.setItem(key(),session.session)
        if(scenario==="occupied")note("Scan twice. A different serial will take the first address on the second scan.")
    }else if(action==="scan"){
        scanning=true
        if(!sandbox)report=null
        draw()
        try{
            if(sandbox)session=await rpc("scan")
            else{report=await request("/discovery",selectedGroups.length?{groups:selectedGroups}:{});registered=(await request("")).printers}
        }finally{scanning=false;draw()}
        return
    }else if(action==="cancel"){await rpc("cancel");return}
    else if(action==="stop"||action==="end"){
        await rpc("stop",{session:action==="end"?sessions[i].session:session.session})
        session=null;sessions=[];sessionStorage.removeItem(key());draw()
        sessions=(await rpc("list")).sessions;note("Session stopped. Its virtual devices, settings and captures were cleared.")
    }else if(action==="activate"){
        const selected=Array.from(page.querySelectorAll("input[data-id]:checked"),b=>{
            const [,name,location]=b.closest("tr").querySelectorAll("input")
            return {euid:b.dataset.id,revision:Number(b.dataset.revision),name:name.value,location:location.value}
        })
        if(!selected.length)throw Error("Select a draft to activate.")
        let result
        if(sandbox){session=await rpc("activate",{selected});result=session.activation}
        else{result=await request("/activate",selected);registered=(await request("")).printers}
        note(result.map(r=>`${r.euid} · ${r.reason||r.status}`).join(" / "))
    }else if(action==="move")session=await rpc("move",{device:i})
    else if(action==="more"){
        const choice=await dialog("Simulation actions",picker("choice","Action",[["refresh","Read device"],["backup","Capture settings for this session"],["recovery","Compare and restore"],["assign","Set P2 to this device’s handle"],["reset","Clear virtual metadata"],["conflict","Set P2 to another device’s handle"],["preview","Preview public example"],...(allowed("print")?[["private","Preview active private label"]]:[]),["capture","Capture ZPL only"]])+`<label>ZPL for capture<textarea name="label" rows="3"></textarea></label>`,"Apply")
        if(!choice)return
        if(choice.choice==="recovery"){
            await recovery(i)
            draw()
            return
        }
        if(["preview","private"].includes(choice.choice)){
            const form=choice.choice==="private"?await privateLabel(i):
                await dialog("Simulation label",picker("sample","Public example",Object.entries(session.examples)),"Preview")
            if(!form)return
            session=await rpc("preview",{device:i,...form})
            const proof=session.preview
            const png=await request("/preview",{mode:"zpl",name:proof.name,source:proof.label,
                width:proof.width,height:proof.height,density:proof.density})
            const capture=await dialog("Simulation · "+proof.name+(proof.private?" · private v":" · public r")+proof.revision,
                `<p>${esc(session.devices[i].profile.serial)} · ${proof.density} dots/mm · ${proof.width} × ${proof.height} mm</p>
                <img style="max-width:100%" src="data:image/png;base64,${png.image}" alt="Simulated label preview">
                <p>${esc(png.warnings.join(" · "))}</p><pre>${esc(proof.label)}</pre>`,"Capture in simulation")
            if(!capture)return
            session=await rpc("capture",{device:i,...form,preview_id:proof.preview_id})
            note("Simulation capture saved for this session.")
        }else session=await rpc(choice.choice,{device:i,label:choice.label})
        if(session.backup)note("Settings captured for this session only · "+session.backup.configuration_euid)
        if(session.metadata)note(session.metadata.state+" · "+session.metadata.detail)
        if(choice.choice==="capture")note("Captured in simulation · "+session.captured)
    }
    draw()
}
async function discovery(){
    preset()
    registered=(await request("")).printers
    page.addEventListener("click",e=>{
        const b=e.target.closest("[data-act]")
        if(b)run(()=>act(b.dataset.act),b)
    })
    draw()
}
export {discovery}
