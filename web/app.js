const main = document.querySelector('main')
if(window.managed && !window.production && /^#session=[a-f0-9]{64}$/.test(location.hash)){
  sessionStorage.paper=location.hash.slice(9)
  history.replaceState(null,'','#paper')
}
let list = window.managed ? [] : JSON.parse(sessionStorage.snapshots || 'null') || strategies
let manager, offline = true
let filter = '全部'
const esc = v => String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const colors = ['#306be8','#ce791d','#008778','#9760c2']
const heading = (name, more='') => `<div class="bar"><h1>${esc(name)}</h1>${more}</div>`
const badge = state => `<span class="badge" data-state="${esc(state)}">${esc(state)}</span>`
const button = (name, action, cls='') => `<button class="${cls}" data-action="${action}">${name}</button>`
const metrics = rows => (rows || []).map(([label,value,unit]) => `<div class="metric"><small>${esc(label)}</small><strong class="${/^\+/.test(value)?'gain':/^[-−]/.test(value)?'loss':''}">${esc(value)}</strong> ${unit?'<small>'+esc(unit)+'</small>':''}</div>`).join('')
const table = (labels,rows) => `<div class="scroll"><table><thead><tr>${labels.map(x=>'<th>'+esc(x)+'</th>').join('')}</tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(x=>'<td>'+esc(x)+'</td>').join('')+'</tr>').join('')}</tbody></table></div>`
const panel = (title,content) => content ? `<section class="panel"><h3>${title}</h3>${content}</section>` : ''
const fold = (title,content) => content ? `<details><summary>${title}</summary>${content}</details>` : ''

function chart(s, mini=false){
  if(!s.series?.length) return ''
  const lines = mini ? s.series.slice(0,1) : s.series
  const values = lines.flatMap(([,a])=>a.filter(Number.isFinite))
  if(!values.length) return ''
  const min = Math.min(...values), max = Math.max(...values)
  const w = mini ? 146 : 540, h = mini ? 42 : 185
  const y = v => 5+(max-v)/(max-min||1)*(h-10)
  const paths = lines.map(([label,a],i)=>{
    const path = a.map((v,j)=>v==null?'':(a[j-1]==null?'M':'L')+(3+j*(w-6)/Math.max(1,a.length-1))+','+y(v)).join(' ')
    const color = colors[i%colors.length]
    return `<path d="${path}" stroke="${color}" stroke-width="${mini?1.8:2.4}" stroke-linejoin="round" ${i?'stroke-dasharray="6 4"':''}/>`+
      (a.at(-1)==null?'':`<circle cx="${w-3}" cy="${y(a.at(-1))}" r="3" fill="${color}"/>`)
  }).join('')
  const grid = mini?'':[0,.5,1].map(f=>`<path d="M0 ${5+f*(h-10)}H${w}" stroke="#e4e9f0"/>`).join('')
  const svg = `<svg class="${mini?'spark':'plot'}" viewBox="0 0 ${w} ${h}" fill="none" role="img" aria-label="${esc(lines[0][0])}走势">${grid+paths}</svg>`
  if(mini) return svg
  return panel('运行走势',lines.map(([name,a],i)=>`<span class="legend" style="color:${colors[i%4]}">${esc(name)} ${esc(a.at(-1)??'')}</span>`).join('')+
    `<div class="graph"><div><small>${max}</small><small>${min}</small></div>${svg}</div><div class="axis">${(s.window||[]).map(t=>'<small>'+esc(t)+'</small>').join('')}</div>`)
}

function risk(s){
  return `<div class="risk"><b>策略记录</b> ${esc(s.risk[0])}　<b>账户持仓</b> ${esc(s.risk[1])}　<b>活动委托</b> ${esc(s.risk[2])}</div>`
}
function status(s){
  if(s.state==='已归档') return esc(s.result)
  if(s.state==='已停止') return window.managed ? (s.result?esc(s.result)+' · 未执行平仓或撤单':'等待启动') : '已停止判断，未执行平仓或撤单'
  return (s.stage?'<b>'+esc(s.stage)+'</b>':'')+esc(s.message||'')
}
function card(s){
  return `<a href="#${s.id}" class="card" data-state="${s.state}">
    <div class="row"><div class="name"><h3>${esc(s.name)}</h3><small>${s.kind}　·　${esc(s.age)}</small></div>
    ${metrics(s.metrics)}${chart(s,true)}<span class="arrow">›</span></div>
    <div class="message">${window.production&&s.alive&&s.stage==='等待授权'?'请查看策略详情':status(s)}</div>${s.state==='已停止'&&(!window.managed||s.end)?risk(s):''}</a>`
}
function home(){
  const tabs = ['全部','一次性','长期','组合'].map(x=>button(x,'filter',filter===x?'selected':'')).join('')
  return heading('交易策略',(window.production?button('新建策略','create','primary'):'')+'<div class="filters">'+tabs+'</div>')+
    (['运行中','异常','已停止'].map(state=>{
      const rows = list.filter(s=>s.state===state && (filter==='全部'||s.kind===filter))
      return rows.length?`<h2>${badge(state)} <small>${rows.length}</small></h2>`+rows.map(card).join(''):''
    }).join('')||'<p>当前分类没有策略</p>')
}
function historyPage(){
  return heading('历史归档')+(list.filter(s=>s.state==='已归档').map(s=>
    `<a class="card archive" href="#${s.id}"><div><h3>${esc(s.name)}</h3><small>${esc(s.start)} — ${esc(s.end)}</small></div><span>${esc(s.result)}</span>${metrics((s.settled?s.metrics:[])?.filter(m=>m[0]==='策略盈亏'))}<span class="arrow">›</span></a>`).join('')||'<p>暂无归档</p>')
}
function productionServices(active){
  const data=manager?.services||{}
  const states={READY:'已就绪',CONNECTING:'连接中',NOT_CONNECTED:'未连接',DISCONNECTED:'已断开',
    NETWORK_CONNECTED:'网络已连接',AUTHENTICATED_INITIALIZING:'已认证，初始化中',
    AUTHENTICATION_FAILED:'认证失败',WAITING_MANUAL:'等待人工处理',DISABLED:'已禁用',
    STOPPED:'已停止',UNKNOWN:'未知',UNAVAILABLE:'不可用'}
  const markets=active.flatMap(s=>Object.values(s.markets||{}))
  const feed=markets.includes('offline')?'连接中断':
    markets.includes('stale')?'等待有效行情':markets.includes('live')?
      (markets.includes('unavailable')?'部分不可用':'正常'):'无订阅'
  const gateways=Object.entries(data.gateways||{}).map(([name,state])=>
    ['Gateway · '+name,offline?'未知':states[state]||state])
  const flag=(value,on,off)=>offline||typeof value!=='boolean'?'未知':value?on:off
  return [
    ['Trading Server RPC',flag(data.rpc,'已连接','连接中断')],
    ...(gateways.length?gateways:[['Gateway','未知']]),
    ['行情',offline?'未知':feed],
    ['Web / Manager',offline?'连接中断':manager?.error||'运行正常'],
    ['生产实盘执行',flag(data.execution,'已开启','已关闭')]
  ]
}
function system(){
  const active = list.filter(s=>window.managed?s.alive:['运行中','异常'].includes(s.state))
  const faults = list.filter(s=>s.fault&&s.state!=='已归档')
  const summary=(s,text)=>window.production&&s.requiresReview&&/授权|审核/.test(text)?'请查看策略详情':text
  const link = offline?'未知':!active.length?'待启动':active.every(s=>s.rpc)?'已连接':'连接中断或初始化'
  return heading('系统状态')+panel('连接与服务',table(['服务','状态'],window.production?productionServices(active):window.managed?[
    ['Trading Server RPC',link],['Gateway · SIM_A',link],
    ['行情',offline?'未知':!active.length?'待启动':active.every(s=>s.metrics&&!s.fault)?'正常':'等待有效行情'],
    ['Web / Manager',offline?'连接中断':manager?.error||manager?.version]
  ]:[
    ['Trading Server RPC','已连接'],['Gateway · IB / CTP / Binance','已就绪'],
    ['行情',faults.length?'部分延迟':'正常'],['Web / Manager','原型 v0.1 · 模拟运行']]))+
    panel('策略进程',active.map(s=>`<a class="item" href="#${s.id}">${esc(s.name)}<span>${esc(window.managed&&offline?'未知':summary(s,s.health||'心跳正常'))}　›</span></a>`).join('')||'无运行进程')+
    panel('异常信息',faults.map(s=>`<a class="item loss" href="#${s.id}">${esc(s.name)} · ${esc(summary(s,s.fault))}　›</a>`).join(''))
}
function detail(s){
  const archived = s.state==='已归档', stopped = s.state==='已停止'
  const trade=window.production&&s.requiresReview
  const review=trade&&s.reviewEnabled
  const remaining=Math.max(0,Math.ceil((s.until||0)-Date.now()/1000))
  const actions = archived?button('恢复归档','restore'):stopped?
    (window.production?button('编辑源码','edit'):'')+(window.managed&&!s.end?'':button('归档','archive'))+(!window.managed&&(s.fault||s.settled)?'':trade&&!review?'':window.production&&s.hasState?button(trade?'审核并全新启动':'全新启动','start')+button(trade?'审核并恢复':'恢复运行','resume','primary'):button(trade?'审核并运行':s.paper?'审核并启动':'启动策略','start','primary')):
    (review&&s.reviewId&&['已授权','等待授权'].includes(s.authorization)?button(s.authorization==='已授权'?'撤销授权':'审核权限','approval'):'')+(s.grant==='ACTIVE'?button('撤销授权','revoke'):'')+button('停止策略','stop')
  const steps = s.steps?.map((x,i)=>`<li class="${i<s.completed?'done':i===s.completed&&!stopped&&!archived?'now':''}">${esc(x)}</li>`).join('')
  const events = s.events?.map(([t,x])=>`<div class="event"><small>${esc(t)}</small>${esc(x)}</div>`).join('')
  const param = s.param ? `<form><label>${esc(s.param[0])} <input aria-label="交易参数" type="number" step="any" min="0.000001" required value="${s.next??s.param[1]}" ${archived?'disabled':''}></label>
    ${archived?'':'<button>保存</button>'}</form><p>本次参数 ${s.param[1]}${s.next!=null?' · 已保存 '+s.next:''}${archived?'':' · 修改在下次启动时生效'}</p>`:''
  return `<a class="back" href="#${archived?'history':'home'}">‹　${archived?'历史归档':'交易策略'}</a>`+
    heading(s.name,'<div class="actions">'+actions+'</div>')+
    `<div class="meta">${badge(s.state)}　${s.kind} · ${archived?esc(s.start)+' — '+esc(s.end):esc(s.age)}</div>
    <section class="panel" data-state="${s.state}">${(archived||stopped)&&!s.settled&&s.metrics?.length?"<p>停止时快照 · 非结算结果</p>":""}<div class="numbers">${metrics(s.metrics)}</div>
    <div class="message">${status(s)}</div>${s.state!=='运行中'||s.paper?risk(s):''}
    ${s.grant?'<small>模拟授权 · '+esc(s.grant==='ACTIVE'&&!s.alive?'已停止':({ACTIVE:'有效至 '+s.until,REVOKED:'已撤销',EXPIRED:'已到期',INSTANCE_CHANGED:'已失效'})[s.grant]||'已失效')+'</small>':''}
    ${trade?'<p>'+(!review?'交易服务未接入':(!s.alive?'未授权':s.authorization==='已授权'?'已授权 · 剩余 '+remaining+' 秒':esc(s.authorization||'未授权'))+(s.alive&&s.execution===false?' · 实盘执行已关闭':''))+' · 停止不撤单、不平仓</p>':''}
    ${s.fault?'<p class="loss">'+esc(s.faultHint||s.fault)+'</p>':''}</section>
    <div class="columns">${chart(s)}${panel('执行进度',steps?'<ol>'+steps+'</ol>':'')}</div>`+
    (s.table?panel('组合明细',table(...s.table)):'')+panel('最近动态',events)+
    fold('策略参数',param)+fold('委托与成交', (s.orders?table(['委托','方向','数量','价格','状态'],s.orders):'暂无委托')+
      (s.fills?table(['成交时间','委托','数量','成交价'],s.fills):'暂无成交'))+
    fold(window.production?'策略源码':'策略源码 · 示例片段','<pre>'+esc(s.source)+'</pre>')+fold('运行日志','<pre>'+esc(s.log)+'</pre>')
}
const current = ()=>list.find(s=>s.id===location.hash.slice(1))
function render(){
  const s = current()
  const page = s?(s.state==='已归档'?'history':'home'):location.hash.slice(1)||'home'
  document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.hash==='#'+page))
  const opened=[...main.querySelectorAll('details')].map(d=>d.open)
  const field=main.querySelector('input')
  const editing=field&&field===document.activeElement
  main.innerHTML = s?detail(s):page==='history'?historyPage():page==='system'?system():home()
  if(window.managed){
    if(main.dataset.path===location.hash){
      main.querySelectorAll('details').forEach((d,i)=>d.open=!!opened[i])
      const input=main.querySelector('input')
      if(input&&field&&field.value!==field.defaultValue) input.value=field.value
      if(input&&editing) input.focus({preventScroll:true})
    }
    main.dataset.path=location.hash
    main.querySelectorAll('button[data-action]:not([data-action="filter"]),form button').forEach(b=>b.disabled=offline)
    const input=main.querySelector('input')
    if(input){input.min=1;input.step=1;input.max=2147483647}
  }
  document.title = main.querySelector('h1').textContent+' · Strategy Server'
}
function save(){
  sessionStorage.snapshots = JSON.stringify(list)
  render()
}
main.onclick = e=>{
  const action = e.target.dataset.action
  if(!action) return
  if(action==='filter'){filter=e.target.textContent;render();return}
  const s = current()
  if(window.production&&['create','edit'].includes(action)) return editor(action==='edit'?s:null)
  if(action==='approval'&&s?.reviewEnabled&&s.run)return s.authorization==='已授权'?decide(s,'revoke'):reviewRun(s)
  if(window.managed) return execute(s,action)
  const now = new Date().toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
  if(action==='stop'){
    s.state='已停止'
    s.end=now
    s.age=now
    s.log+='\n'+now+' 模拟停止，未平仓或撤单'
  }
  if(action==='start'){
    s.state='运行中'
    s.age='刚刚启动'
    s.start=now
    s.end=null
    delete s.result
    s.log+='\n'+now+' 模拟启动'
    if(s.next!=null || s.series){
      s.param[1]=s.next??s.param[1]
      delete s.next
      s.message='等待首个行情快照'
      delete s.series
      delete s.metrics
      delete s.steps
      s.stage='初始化'
    }
  }
  if(action==='archive'){
    s.state='已归档'
    s.start ||= s.window?.[0]
    s.end ||= s.age
    s.result ||= '手动停止 · 未平仓或撤单'
  }
  if(action==='restore'){s.state='已停止';s.age=s.end}
  save()
}
main.onsubmit = e=>{
  e.preventDefault()
  if(window.managed) return execute(current(),'param',e.target.querySelector('input').valueAsNumber)
  current().next=e.target.querySelector('input').valueAsNumber
  save()
  main.querySelector('details').open=true
}
window.onhashchange=()=>{render();window.scrollTo(0,0)}
function update(data){
  manager=data
  list=data.items
  document.querySelector('.demo').textContent=offline?'连接中断 · 最后快照':data.error?'进程核对异常':window.production?data.version:'模拟数据'
  render()
}
async function editor(item){
  const box=document.createElement('dialog')
  box.className='review editor'
  box.innerHTML='<h3>'+(item?'编辑源码':'新建策略')+'</h3><p>Python 3.13 · 保存不授权 · 交易需审核　<a href="api/capabilities" target="_blank" rel="noopener">区域能力 ↗</a></p>'+
    '<textarea spellcheck="false" aria-label="Python 策略源码" placeholder="粘贴完整 Python 策略，包含 STRATEGY 和 def run(engine)"></textarea>'+
    '<p class="loss" role="alert"></p><div class="actions"><button>取消</button><button class="primary">保存</button></div>'
  document.body.append(box)
  if(item?.hasState)box.querySelector('p').prepend('保存新版本后需全新启动。')
  const code=box.querySelector('textarea'), msg=box.querySelector('[role=alert]')
  const [cancel,save]=box.querySelectorAll('button')
  box.onclose=()=>box.remove()
  cancel.onclick=()=>box.close()
  box.showModal()
  let path='api/source'
  if(item){
    save.disabled=code.disabled=true
    try{
      const r=await fetch('api/source/'+item.id)
      const d=await r.json()
      if(!r.ok) throw Error(d.detail)
      path+='?'+new URLSearchParams({slot:item.id,installation:d.installation})
      code.value=d.source
      save.disabled=code.disabled=false
    }catch(e){msg.textContent=e.message;return}
  }
  code.focus()
  code.onkeydown=e=>{
    if(e.key==='Tab'&&!e.shiftKey){
      e.preventDefault()
      code.setRangeText('    ',code.selectionStart,code.selectionEnd,'end')
    }
  }
  save.onclick=async()=>{
    save.disabled=true
    try{
      const r=await fetch(path,{method:'POST',headers:{'X-Strategy':'local'},body:code.value})
      const d=await r.json()
      if(!r.ok) throw Error(d.detail)
      box.close()
      filter='全部'
      update(d)
      location.hash=item?d.id:'home'
    }catch(e){msg.textContent=e.message;save.disabled=false}
  }
}
async function decide(s,action,minutes=0,box=null){
  const payload={action,minutes,installation:s.installation,version:s.strategyVersion,run:s.run,reviewId:s.reviewId}
  try{
    const response=await fetch('api/'+s.id+'/decision',{method:'POST',headers:{'X-Strategy':'local','Content-Type':'application/json'},body:JSON.stringify(payload)})
    const data=await response.json()
    if(!response.ok)throw Error(data.detail||'授权状态未确认')
    box?.close()
  }catch(e){
    if(box){
      box.querySelector('[role=alert]').textContent=e.message
      box.querySelectorAll('button').forEach(b=>b.disabled=false)
    }else document.querySelector('.demo').textContent=e.message
  }
}
function reviewRun(s){
  if(!s.reviewId||document.querySelector('dialog.review'))return
  const m=s.metadata,box=document.createElement('dialog')
  box.className='review'
  const rules=Object.entries(m.rules||{}).map(([symbol,r])=>
    '<p><strong>'+esc(symbol)+'</strong> · '+esc(r.types.join(' / '))+' · '+esc(r.sides.join(' / '))+
    '<br>单笔 '+esc(r.max_volume)+' · 累计 '+esc(r.max_total_volume)+' · 限价 '+esc(r.limit_range?.join(' – ')||'不适用')+'</p>').join('')
  box.innerHTML='<h3>'+esc(s.name)+' · '+(s.resuming?'恢复运行':'全新启动')+'</h3>'+
    '<p>'+esc(m.gateway)+' · '+esc(m.account)+'<br>合约 '+esc((m.symbols||[m.symbol]).join('、'))+'</p>'+rules+
    '<p>权限 '+esc(m.permissions.join('、'))+'<br>撤销自身委托 '+(m.permissions.includes('cancel')?'允许':'禁止')+'</p>'+
    '<details><summary>源码版本 '+esc(s.strategyVersion.slice(0,12))+'</summary><p>'+esc(s.strategyVersion)+'<br>运行 '+esc(s.run)+'<br>依赖 '+esc(s.dependencies)+'</p><pre>'+esc(s.source)+'</pre></details>'+
    '<p>'+(s.execution?'授权范围内自动交易，无逐笔确认。':'实盘执行已关闭，报单和撤单将被拒绝。')+'停止或撤权不撤单、不平仓。</p>'+
    '<form><label>有效期（分钟） <input type="number" min="1" step="1" required></label><p role="alert" class="loss"></p>'+
    '<div class="actions"><button type="button">取消</button><button class="primary">授权并运行</button></div></form>'
  document.body.append(box)
  box.onclose=()=>box.remove()
  const send=action=>{
    if(offline||current()?.reviewId!==s.reviewId||current().authorization!=='等待授权'){box.close();return}
    box.querySelectorAll('button').forEach(b=>b.disabled=true)
    decide(s,action,action==='approve'?box.querySelector('input').valueAsNumber:0,box)
  }
  box.querySelector('form').onsubmit=e=>{e.preventDefault();send('approve')}
  box.querySelector('button').onclick=()=>send('deny')
  box.oncancel=e=>{e.preventDefault();send('deny')}
  box.showModal()
}
async function execute(s,action,value){
  if(offline||!s)return
  if(s.paper&&action==='start')return paperAction('review')
  if(s.paper&&action==='revoke')return paperAction('revoke',s.id)
  try{
    const query=action==='resume'||(action==='start'&&s.requiresReview)?'?installation='+encodeURIComponent(s.installation):value?'?value='+value:''
    const res=await fetch('api/'+s.id+'/'+action+query,{method:'POST',headers:{'X-Strategy':'local'}})
    const data=await res.json()
    if(!res.ok)throw Error(typeof data.detail==='string'?data.detail:'操作未完成')
    if(action==='start'&&current()?.id===s.id) location.hash=data.id
    update(data)
    if(s.requiresReview&&['start','resume'].includes(action)){
      for(let i=0;i<40;i++){
        const row=current()
        if(!row||row.installation!==s.installation||!row.alive)break
        if(row.run&&row.run!==s.run&&row.authorization==='等待授权')return reviewRun(row)
        await new Promise(resolve=>setTimeout(resolve,250))
      }
    }
  }catch(error){
    document.querySelector('.demo').textContent=error.message
  }
}
async function paperAction(action,run=''){
  try{
    const res=await fetch('/paper/'+action+'?run='+encodeURIComponent(run),{
      method:'POST',headers:{'X-Paper':sessionStorage.paper||''}})
    const data=await res.json()
    if(!res.ok)throw Error(data.detail||'请检查模拟环境')
    if(action!=='review'){
      if(data.id) location.hash=data.id
      update(data)
      return
    }
    const {scope:p,binding:b}=data.spec
    const dialog=document.createElement('dialog')
    dialog.className='review'
    dialog.innerHTML=`<h3>本次模拟交易授权</h3>
      <p>${esc(p.gateway)} · ${esc(p.account)} · ${esc(p.symbol)}</p>
      <p>${p.actions.includes('cancel')?'限价买入、撤销本实例委托':'仅限价买入'}，有效 ${p.seconds} 秒。范围内自动执行，不逐笔确认。</p>
      <p>价格 ${p.min_price}–${p.max_price}，单笔最多 ${p.max_qty} 手，累计最多 ${p.max_orders} 笔，持仓加挂单最多 ${p.max_exposure} 手。按合约乘数计算的累计委托金额上限 ${p.max_notional} USD。</p>
      <p>停止或撤权不会平仓或撤销挂单。</p>
      ${fold('审核源码与依赖','<pre>'+esc(data.source)+'\n'+esc(JSON.stringify(b,null,2))+'</pre>')}
      <small>实例 ${esc(data.run)}</small>
      <form method="dialog" class="actions"><button value="cancel">取消</button><button value="approve" class="primary">授权并启动</button></form>`
    document.body.append(dialog)
    dialog.onclose=()=>{
      dialog.remove()
      if(dialog.returnValue==='approve')paperAction('approve',data.run)
    }
    dialog.showModal()
  }catch(error){
    const message=document.createElement('p')
    message.className='loss'
    message.textContent=error.message
    main.before(message)
    setTimeout(()=>message.remove(),6000)
  }
}
function connect(){
  const ws=new WebSocket(new URL('ws',location.href.replace(/^http/,'ws')))
  ws.onmessage=e=>{offline=false;update(JSON.parse(e.data))}
  ws.onclose=e=>{
    if(window.production && e.code===4401)return location.reload()
    offline=true
    if(manager)update(manager)
    else document.querySelector('.demo').textContent='连接中断'
    setTimeout(window.production?checkSession:connect,1000)
  }
}
function checkSession(){
  fetch('api/status').then(r=>{if(r.status===401) location.reload();else connect()}).catch(connect)
}
if(window.production) checkSession()
else if(window.managed) connect()
else render()
