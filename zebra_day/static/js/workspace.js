import { $,root,page,esc,options,btn,field,picker,title,blank,tag,table,time,age,state,allowed,siblings,api,request,run,dialog,note,announce,fail } from "./workbench.js"
import {discovery} from "./discovery.js"
import {labels,printDesk} from "./designer.js"
const printerIcon='<i><svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M6 8V3h12v5M6 17H3V8h18v9h-3M6 14h12v7H6zM16 11h2"/></svg></i>'
const params=new URLSearchParams(location.search)
const unique=values=>Array.from(new Set(values))
let rows=[],rate,filter="All printers",scope="Lab",search=""
const permits=(r,action)=>state.scopes.find(x=>x.code===r.home)?.rights.includes(action)
const tone=s=>["Ready","submitted","active"].includes(s)?"good":["Blocked","Unreachable","Identity conflict","not_sent"].includes(s)?"alert":["Draft","draft","dispatch_pending"].includes(s)?"blue":"pending"
function nav(lab) {
    const q=new URLSearchParams(location.search)
    if(lab)q.set("lab",lab)
    for(const key of ["printer_euid","label_zpl_style","session"])q.delete(key)
    const path=state.screen==="printers"?"/printers":location.pathname
    location.assign(path+"?"+q.toString())
}
async function start() {
    state.scopes=await api("/api/v1/fleet/scope")
    if(!state.scopes.length) {
        page.innerHTML=blank("No lab access","Ask your organization administrator to grant access to a lab.")
        return
    }
    const requested=root.dataset.lab||params.get("lab")
    const pick=requested?state.scopes.find(s=>s.code===requested):
        state.scopes.find(s=>s.code===sessionStorage.getItem("zebra.lab"))
    if(requested&&!pick)throw Error("This lab is unavailable to your account.")
    if(!pick&&state.scopes.length>1){
        page.innerHTML=title("Choose a lab","Your printer and label choices follow this selection.")+
            `<div class="zd-rack">${state.scopes.map(s=>`<button class="zd-pick" data-lab="${esc(s.code)}">${esc(s.code)}<small>${esc(s.organization)} / ${esc(s.site)}</small></button>`).join("")}</div>`
        page.onclick=e=>{const b=e.target.closest("[data-lab]");if(b)nav(b.dataset.lab)}
        return
    }
    const lab=state.lab=pick||state.scopes[0]
    sessionStorage.setItem("zebra.lab",lab.code)
    $("zd-scope").hidden=false
    $("org").innerHTML=options(unique(state.scopes.map(x=>x.organization)),lab.organization)
    $("site").innerHTML=options(unique(state.scopes.filter(x=>x.organization===lab.organization).map(x=>x.site)),lab.site)
    $("lab").innerHTML=options(state.scopes.filter(x=>x.organization===lab.organization&&x.site===lab.site).map(x=>x.code),lab.code)
    $("org").onchange=()=>nav(state.scopes.find(x=>x.organization===$("org").value).code)
    $("site").onchange=()=>nav(state.scopes.find(x=>x.organization===lab.organization&&x.site===$("site").value).code)
    $("lab").onchange=()=>nav($("lab").value)
    $("mode").innerHTML=tag(lab.library==="versioned"?"Versioned library":"Existing library","blue")
    for(const a of document.querySelectorAll(".zd-nav a"))a.href+="?lab="+encodeURIComponent(lab.code)
    if(!lab.registered){
        page.innerHTML=blank("Register this lab","This configured lab has no registry record yet.",allowed("manage")?btn("bind","Register lab","zd-primary"):"")
        return
    }
    if(state.screen==="discovery")return discovery()
    if(state.screen==="templates")return labels()
    if(state.screen==="print")return printDesk()
    if(state.screen==="jobs")return jobs()
    await fleet()
}
async function fleet(){
    const lab=state.lab
    const selected=scope==="Lab"?[lab]:state.scopes.filter(s=>s.registered&&s.organization===lab.organization&&(scope==="Organization"||s.site===lab.site))
    const sources=await Promise.all(selected.map(s=>api(`/api/v1/fleet/${encodeURIComponent(s.code)}`)))
    rate=sources[selected.indexOf(lab)].rate
    const map=new Map()
    for(const [index,source] of sources.entries())for(const row of source.printers){
        row.visibleIn=selected[index].code
        if(!map.has(row.id)||!row.shared)map.set(row.id,row)
    }
    rows=[...map.values()].sort((a,b)=>Number(attention(b))-Number(attention(a))||a.name.localeCompare(b.name))
    page.innerHTML=title(state.screen==="dashboard"?"Fleet overview":"Printers", `${lab.organization} / ${scope==="Organization"?"All accessible sites":lab.site} · ${rows.length} unique printers`,
        `${scope==="Lab"&&allowed("manage")?btn("settings","Site settings"):""}<a class="zd-button" href="/discovery?lab=${encodeURIComponent(lab.code)}">Discovery</a>${btn("refresh","Refresh status","zd-primary",!rows.some(r=>r.status==="active"))}`)+
        `<div class="zd-stack"><div class="zd-metrics" id="metrics"></div>
        <div class="zd-panel"><div class="zd-tools"><div class="zd-tabs">${["Lab","Site","Organization"].map(s=>`<button type="button" data-act="scope:${s}" aria-pressed="${scope===s}">${s}</button>`).join("")}</div>
        <input type="search" id="search" value="${esc(search)}" placeholder="Find name, serial, model…" aria-label="Find a printer"></div>
        <div id="roster"></div><div class="zd-foot"><small>Refresh reads registered printers. Discovery finds new devices.</small><span class="zd-spacer"></span>
        ${allowed("manage")?`<a href="/printers/${encodeURIComponent(lab.code)}/recovery-cards.pdf">Download lab cards ↓</a>`:""}</div></div></div>`
    $("search").oninput=e=>{search=e.target.value;roster()}
    roster()
}
const attention=r=>["Blocked","Identity conflict","Unreachable"].includes(r.state)
const filters={"All printers":()=>true,"Ready":r=>r.state==="Ready","Needs attention":attention,
    "Check status":r=>["Last read","Stale","Never read"].includes(r.state),"Drafts":r=>r.status==="draft"}
function roster(){
    $("metrics").innerHTML=Object.entries(filters).map(([key,fn])=>`<button class="zd-metric" data-act="filter:${key}" aria-pressed="${filter===key}"><span>${key}</span><strong>${rows.filter(fn).length}</strong></button>`).join("")
    const matches=rows.filter(r=>filters[filter](r)&&[r.name,r.id,r.home,r.model,r.serial,r.address,r.location].join(" ").toLowerCase().includes(search.toLowerCase()))
    $("roster").innerHTML=matches.length?table(["Printer","State","Reported media","Home lab","Last reading",""],matches.map(r=>{
        const m=r.media,i=rows.indexOf(r)
        const action=r.status==="active"&&r.serial&&r.state!=="Identity conflict"&&state.lab.rights.includes("print")&&scope==="Lab"?
            `<a class="zd-button" href="/print?lab=${encodeURIComponent(state.lab.code)}&printer_euid=${encodeURIComponent(r.id)}">Print</a>`:""
        return `<tr><td><div class="zd-machine">${printerIcon}<div><b>${esc(r.name||r.id)}</b><small>${esc(r.model||"Model unknown")} · ${esc(r.density?r.density+" dots/mm":"Density unknown")}</small></div></div></td>
        <td>${tag(r.state,tone(r.state))}<small>${esc(r.faults.join(", "))}</small></td>
        <td>${m.reported_length_mm?esc(m.reported_length_mm)+" mm feed":"Length unknown"}<small>${esc(m.tracking||"Sensor unknown")}</small></td>
        <td>${esc(r.home)}${r.shared?" · Shared":""}<small>${esc(r.location)}</small></td>
        <td>${age(r.observed_at)}<small>${r.waiting?"Waiting · "+time(r.next):r.interval_seconds?"Every "+r.interval_seconds+"s":"Manual"}</small></td>
        <td><div class="zd-actions">${action}${btn("detail:"+i,"Details","zd-plain")}</div></td></tr>`
    }).join("")):blank(rows.length?"No matching printers":"No printers registered",rows.length?"Choose a different filter or search.":"Discover printers on your configured site network or start an isolated simulation.",rows.length?"":'<a class="zd-button zd-primary" href="/discovery">Open Discovery</a>')
}
function transferChoices(){
    return state.scopes.filter(s=>s.registered&&s.organization===state.lab.organization&&
        s.code!==state.lab.code&&s.rights.includes("manage")).map(s=>s.code)
}
function details(r){
    const editable=!!r.path&&permits(r,"manage")&&r.home===state.lab.code
    const m=r.media, facts={"Serial":r.serial,"Zebra Day ID":r.id,"Address":r.address,"Home lab":r.home,"Last attempt":time(r.last_attempt),"Last good reading":time(r.observed_at),
        "Feed length (mm)":m.reported_length_mm,"Feed length (dots)":m.reported_length_dots,"Configured width (dots)":m.configured_print_width_dots,"Tracking":m.tracking,"Sensor":m.sensor,"Method":m.thermal_method,"Labels left":"Unknown","Firmware":r.firmware,
        "Media out":m.paper_out==null?"Unknown":m.paper_out?"Yes":"No","Ribbon out":m.ribbon_out==null?"Unknown":m.ribbon_out?"Yes":"No",
        "Density (dots/mm)":r.density,"Settings changes":r.differences?r.differences.join(", ")||"No changes":"No saved comparison"}
    const idx=rows.indexOf(r)
    page.innerHTML=title(r.name,r.model,btn("back","Back to fleet")+(editable?`<a class="zd-button zd-primary" href="${esc(r.path)}">Identity & recovery</a>`:""))+
    `<div class="zd-layout"><div class="zd-panel zd-pad zd-stack">${tag(r.state,tone(r.state))}<p>${esc(r.faults.join(", "))}</p>
    ${btn("read:"+idx,"Refresh now","",r.status!=="active")}
    <a class="zd-button" href="/jobs?lab=${encodeURIComponent(r.visibleIn)}&printer_euid=${encodeURIComponent(r.id)}">Jobs in ${esc(r.visibleIn)}</a>
    ${editable?btn("edit:"+idx,"Edit name and location")+btn("interval:"+idx,"Monitoring interval")+
        (siblings().length&&r.status==="active"?btn("share:"+idx,"Share with a lab"):"")+
        (transferChoices().length?btn("transfer:"+idx,"Transfer home lab","zd-plain"):""):""}
    </div><div class="zd-panel zd-pad zd-stack"><h2>Device and stock</h2><div class="zd-pair">${Object.entries(facts).map(([key,value])=>`<div><small>${key}</small><p><b>${esc(value??"Unknown")}</b></p></div>`).join("")}</div>
    <p>Feed length follows the paper path. Configured width is a printer setting. Neither identifies a stock SKU.</p></div></div>`
}
async function jobs(){
    const printer=params.get("printer_euid")
    const rows=(await request("/jobs")).filter(job=>!printer||job.printer_euid===printer)
    const states={submitted:"Sent to printer",dispatch_pending:"Pending",dispatch_unknown:"Delivery uncertain",not_sent:"Not sent"}
    page.innerHTML=title(printer?"Jobs · "+printer:"Jobs","A sent job confirms dispatch. Physical output requires inspection.",(printer?'<a class="zd-button" href="/jobs">All jobs</a>':"")+btn("jobs","Reload"))+
    `<div class="zd-panel">${rows.length?table(["Submitted","Label","Printer","Copies","Outcome","Request ID","Submitted by"],rows.map(j=>`<tr><td>${time(j.submitted_at)}</td><td>${esc(j.template||"One-off")} ${j.version?`· v${j.version.number}`:""}</td><td>${esc(j.printer_euid)}</td><td>${esc(j.copies)}</td><td>${tag(states[j.status]||j.status,tone(j.status))}</td><td><code>${esc(j.job_id)}</code></td><td>${esc(j.submitted_by||"Unknown")}</td></tr>`).join("")):blank("No jobs here","Submitted labels will appear in this lab’s history.")}</div>`
}
async function action(value){
    const [act,k]=value.split(":")
    const r=rows[Number(k)]
    if(act==="bind"){await request("/bind",{});location.reload();return}
    if(act==="jobs")return jobs()
    if(act==="scope"){scope=k;filter="All printers";return fleet()}
    if(act==="filter"){filter=k;roster();return}
    if(act==="back")return fleet()
    if(act==="detail")return details(r)
    if(act==="refresh"||act==="read"){
        const picks=(r?[r]:rows).filter(p=>p.status==="active")
        let waiting=0,n=0,failed=0
        for(const p of picks){
            note(`Refreshing ${++n} of ${picks.length} · ${p.name}`)
            const lab=p.visibleIn
            const result=await api(`/api/v1/fleet/${encodeURIComponent(lab)}/printers/${encodeURIComponent(p.id)}/refresh`,{})
            if(["waiting","in progress"].includes(result.state))waiting++
            if(["Identity conflict","Unreachable"].includes(result.state))failed++
        }
        note(`${n} requested · ${waiting} waiting or in progress · ${failed} unavailable`)
        await fleet()
        if(r)details(rows.find(p=>p.id===r.id))
        return
    }
    if(act==="settings"){
        const input=await dialog("Site monitoring",`<p>These rates cover all home printers at ${esc(state.lab.site)}. Refreshes share the same allowance.</p>`+
          field("updates","Updates per period",rate.updates,"number","min=1 required")+
          field("period_seconds","Period in seconds",rate.period_seconds,"number","min=1 required")+
          field("stale_seconds","Stale after seconds · blank uses two intervals",rate.stale_seconds,"number","min=1")+
          field("manual_stale_seconds","Manual reading maximum age in seconds",rate.manual_stale_seconds,"number","min=1"))
        if(!input)return
        await request("/rate",Object.fromEntries(Object.entries(input).map(([k,v])=>[k,v?Number(v):null])),"PUT")
    }else if(act==="share"){
        const input=await dialog("Printer access",picker("recipient","Lab",siblings())+picker("right","Access",[["on","Grant printing"],["off","Revoke printing"]]))
        if(!input)return
        await request(`/printers/${r.id}/share`,{recipient:input.recipient,enabled:input.right==="on"})
    }else if(act==="transfer"){
        const choice=await dialog("Transfer home lab",`<p><b>${esc(r.name)}</b> · ${esc(r.serial)} · ${esc(r.id)}</p>
            <p>${esc(r.home)} will lose ownership. This ends current shares and clears the bench and default label choices. Jobs and saved configurations keep their history. The device itself will not change.</p>`+
            picker("destination","New home",transferChoices()),"Transfer printer")
        if(!choice)return
        const moved=await request("/printers/"+encodeURIComponent(r.id)+"/transfer",{...choice,expected_revision:r.revision})
        note("Transferred to "+moved.lab+(moved.needs_discovery?". Run Discovery in that lab before printing.":"."))
        return fleet()
    }else if(act==="edit"){
        const input=await dialog("Printer details",field("printer_name","Display name",r.name)+field("lab_location","Room or bench",r.location))
        if(!input)return
        await api(`/api/v1/labs/${encodeURIComponent(r.home)}/printers/${r.id}`,{...input,expected_revision:r.revision},"PATCH")
    }else if(act==="interval"){
        const input=await dialog("Monitoring interval",field("seconds","Seconds between readings · blank for manual",r.interval_seconds,"number","min=1"))
        if(!input)return
        await request(`/printers/${r.id}/monitor`,{seconds:input.seconds?Number(input.seconds):null},"PUT")
    }else return
    note("Saved")
    await fleet()
}
page.addEventListener("click",e=>{
    const b=e.target.closest("[data-act]")
    if(b&&(!["templates","discovery","print"].includes(state.screen)||b.dataset.act==="bind"))run(()=>action(b.dataset.act),b)
})
run(async()=>{try{await start()}finally{page.setAttribute("aria-busy","false");if(page.firstElementChild?.matches("p"))page.replaceChildren()}})

