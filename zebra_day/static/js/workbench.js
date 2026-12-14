
const $ = id => document.getElementById(id)
const root = $("studio"), page = $("page")
const esc = value => String(value ?? "")
    .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
    .replace(/"/g,"&quot;").replace(/'/g,"&#39;")
const options = (items,active) => items.map(i=>{
    const [value,label] = Array.isArray(i) ? i : [i,i]
    return `<option value="${esc(value)}" ${String(value)===String(active)?"selected":""}>${esc(label)}</option>`
}).join("")
const btn = (action,title,kind="",disabled=false)=>`<button type="button" class="${kind}" data-act="${esc(action)}" ${disabled?"disabled":""}>${esc(title)}</button>`
const field = (id,label,value="",type="text",attr="")=>`<label>${esc(label)}<input id="${id}" name="${id}" type="${type}" value="${esc(value)}" ${attr}></label>`
const picker = (id,label,items,active)=>`<label>${esc(label)}<select id="${id}" name="${id}">${options(items,active)}</select></label>`
const title = (name,intro,actions="")=>`<div class="zd-title"><div><h1>${esc(name)}</h1><p>${esc(intro)}</p></div><div class="zd-actions">${actions}</div></div>`
const blank = (name,msg,action="")=>`<div class="zd-blank">${$("empty-art").innerHTML}<h2>${esc(name)}</h2><p>${esc(msg)}</p>${action}</div>`
const tag = (text,color="")=>`<span class="zd-tag ${color}">${esc(text)}</span>`
const table = (headers,body)=>`<div class="zd-scroll"><table><thead><tr>${headers.map(x=>`<th scope="col">${esc(x)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`
const time = t => t ? new Date(t).toLocaleString() : "—"
function age(t) {
    if(!t)return "Never read"
    const seconds=Math.max(0,Math.round((Date.now()-Date.parse(t))/1000))
    return seconds < 60 ? "Just now" : seconds < 3600 ? `${Math.floor(seconds/60)} min ago` :
        seconds < 86400 ? `${Math.floor(seconds/3600)} h ago` : `${Math.floor(seconds/86400)} d ago`
}
const state = {screen:root.dataset.screen, scopes:[],lab:null}
const allowed = right=>state.lab.rights.includes(right)
const siblings = ()=>state.scopes.filter(x=>x.organization===state.lab.organization && x.code!==state.lab.code).map(x=>x.code)
const url = path=>`/api/v1/fleet/${encodeURIComponent(state.lab.code)}${path}`
function note(value="") { $("zd-status").textContent=value }
function fail(error) {
    note()
    $("zd-error").hidden=false
    $("zd-error").textContent=error.message || String(error)
    $("zd-error").scrollIntoView({block:"nearest"})
}
async function api(path,body,method) {
    const response=await fetch(path,{method:method||(body===undefined?"GET":"POST"),credentials:"same-origin",
        headers:{Accept:"application/json","Content-Type":"application/json"},body:JSON.stringify(body)})
    if(!response.headers.get("content-type")?.includes("application/json")) throw Error("No service response. Check sign-in and connectivity.")
    const result=await response.json()
    if(!response.ok)throw Error(Array.isArray(result.detail)?result.detail.map(r=>r.msg).join(" · "):result.detail||`Request failed (${response.status})`)
    return result
}
const request=(path,body,method)=>api(url(path),body,method)
async function run(fn,button) {
    if(button?.disabled)return
    $("zd-error").hidden=true
    if(button)button.disabled=true
    try {await fn()}catch(e){fail(e)}finally{if(button?.isConnected)button.disabled=false}
}
function dialog(heading,body,submit="Save") {
    const d=$("zd-dialog"),form=$("dialog-form")
    form.className="zd-stack"
    const h=document.createElement("h2")
    h.textContent=heading
    form.replaceChildren(h)
    if(typeof body==="string")form.insertAdjacentHTML("beforeend",body)
    else form.append(body)
    const buttons=document.createElement("div")
    buttons.className="zd-row"
    buttons.innerHTML='<span class="zd-spacer"></span><button type="button" id="dismiss">Cancel</button><button class="zd-primary" type="submit"></button>'
    buttons.lastElementChild.textContent=submit
    form.append(buttons)
    return new Promise(resolve=>{
        $("dismiss").onclick=()=>d.close()
        let answer=null
        form.onsubmit=event=>{
            event.preventDefault()
            answer=Object.fromEntries(new FormData(form))
            d.close()
        }
        // Finish closing this dialog before opening the next step on the same element.
        d.onclose=()=>{d.onclose=null;resolve(answer)}
        d.showModal()
    })
}
function announce(text) {note(text);$("zd-status").scrollIntoView({block:"nearest"})}
export { $,root,page,esc,options,btn,field,picker,title,blank,tag,table,time,age,state,allowed,siblings,api,request,run,dialog,note,announce,fail }
