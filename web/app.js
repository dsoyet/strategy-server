const main = document.querySelector('main')
const list = JSON.parse(sessionStorage.snapshots || 'null') || strategies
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
  if(s.state==='已停止') return '已停止判断，未执行平仓或撤单'
  return (s.stage?'<b>'+esc(s.stage)+'</b>':'')+esc(s.message||'')
}
function card(s){
  return `<a href="#${s.id}" class="card" data-state="${s.state}">
    <div class="row"><div class="name"><h3>${esc(s.name)}</h3><small>${s.kind}　·　${esc(s.age)}</small></div>
    ${metrics(s.metrics)}${chart(s,true)}<span class="arrow">›</span></div>
    <div class="message">${status(s)}</div>${s.state==='已停止'?risk(s):''}</a>`
}
function home(){
  const tabs = ['全部','一次性','长期','组合'].map(x=>button(x,'filter',filter===x?'selected':'')).join('')
  return heading('交易策略','<div class="filters">'+tabs+'</div>')+
    (['运行中','异常','已停止'].map(state=>{
      const rows = list.filter(s=>s.state===state && (filter==='全部'||s.kind===filter))
      return rows.length?`<h2>${badge(state)} <small>${rows.length}</small></h2>`+rows.map(card).join(''):''
    }).join('')||'<p>当前分类没有策略</p>')
}
function historyPage(){
  return heading('历史归档')+(list.filter(s=>s.state==='已归档').map(s=>
    `<a class="card archive" href="#${s.id}"><div><h3>${esc(s.name)}</h3><small>${esc(s.start)} — ${esc(s.end)}</small></div><span>${esc(s.result)}</span>${metrics((s.settled?s.metrics:[])?.filter(m=>m[0]==='策略盈亏'))}<span class="arrow">›</span></a>`).join('')||'<p>暂无归档</p>')
}
function system(){
  const active = list.filter(s=>['运行中','异常'].includes(s.state))
  const faults = list.filter(s=>s.fault)
  return heading('系统状态')+panel('连接与服务',table(['服务','状态'],[
    ['Trading Server RPC','已连接'],['Gateway · IB / CTP / Binance','已就绪'],
    ['行情',faults.length?'部分延迟':'正常'],['Web / Manager','原型 v0.1 · 模拟运行']]))+
    panel('策略进程',active.map(s=>`<a class="item" href="#${s.id}">${esc(s.name)}<span>心跳正常　›</span></a>`).join('')||'无运行进程')+
    panel('异常信息',faults.map(s=>`<a class="item loss" href="#${s.id}">${esc(s.name)} · ${esc(s.fault)}　›</a>`).join(''))
}
function detail(s){
  const archived = s.state==='已归档', stopped = s.state==='已停止'
  const actions = archived?button('恢复归档','restore'):stopped?
    button('归档','archive')+(s.fault||s.settled?'':button('启动策略','start','primary')):button('停止策略','stop')
  const steps = s.steps?.map((x,i)=>`<li class="${i<s.completed?'done':i===s.completed&&!stopped&&!archived?'now':''}">${esc(x)}</li>`).join('')
  const events = s.events?.map(([t,x])=>`<div class="event"><small>${esc(t)}</small>${esc(x)}</div>`).join('')
  const param = s.param ? `<form><label>${esc(s.param[0])} <input aria-label="交易参数" type="number" step="any" min="0.000001" required value="${s.next??s.param[1]}" ${archived?'disabled':''}></label>
    ${archived?'':'<button>保存</button>'}</form><p>本次参数 ${s.param[1]}${s.next!=null?' · 已保存 '+s.next:''}${archived?'':' · 修改在下次启动时生效'}</p>`:''
  return `<a class="back" href="#${archived?'history':'home'}">‹　${archived?'历史归档':'交易策略'}</a>`+
    heading(s.name,'<div class="actions">'+actions+'</div>')+
    `<div class="meta">${badge(s.state)}　${s.kind} · ${archived?esc(s.start)+' — '+esc(s.end):esc(s.age)}</div>
    <section class="panel" data-state="${s.state}">${(archived||stopped)&&!s.settled&&s.metrics?.length?"<p>停止时快照 · 非结算结果</p>":""}<div class="numbers">${metrics(s.metrics)}</div>
    <div class="message">${status(s)}</div>${s.state!=='运行中'?risk(s):''}
    ${s.fault?'<p class="loss">'+esc(s.faultHint||s.fault)+'</p>':''}</section>
    <div class="columns">${chart(s)}${panel('执行进度',steps?'<ol>'+steps+'</ol>':'')}</div>`+
    (s.table?panel('组合明细',table(...s.table)):'')+panel('最近动态',events)+
    fold('策略参数',param)+fold('委托与成交', (s.orders?table(['委托','方向','数量','价格','状态'],s.orders):'暂无委托')+
      (s.fills?table(['成交时间','委托','数量','成交价'],s.fills):'暂无成交'))+
    fold('策略源码 · 示例片段','<pre>'+esc(s.source)+'</pre>')+fold('运行日志','<pre>'+esc(s.log)+'</pre>')
}
const current = ()=>list.find(s=>s.id===location.hash.slice(1))
function render(){
  const s = current()
  const page = s?(s.state==='已归档'?'history':'home'):location.hash.slice(1)||'home'
  document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.hash==='#'+page))
  main.innerHTML = s?detail(s):page==='history'?historyPage():page==='system'?system():home()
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
  current().next=e.target.querySelector('input').valueAsNumber
  save()
  main.querySelector('details').open=true
}
window.onhashchange=()=>{render();window.scrollTo(0,0)}
render()
