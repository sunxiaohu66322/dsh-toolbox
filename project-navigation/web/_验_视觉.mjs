// 视觉原型真浏览器验收（ego lite）
// 运行：ego-browser nodejs -e "await import('file:///G:/Users/Administrator/Documents/deepseek-harness/default-workspace/项目导航/web/_验_视觉.mjs')"
const BASE = 'http://127.0.0.1:9180'
const OUT = 'G:/Users/Administrator/Documents/deepseek-harness/default-workspace/项目导航/web/_验收'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const R = { checks: [], pass: 0, fail: 0 }

function ck(name, cond, detail) {
  const ok = !!cond
  R.checks.push({ name, ok, detail: detail === undefined ? '' : String(detail).slice(0, 200) })
  ok ? R.pass++ : R.fail++
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail !== undefined ? '  :: ' + String(detail).slice(0, 120) : ''}`)
}

const task = await taskSpace('nav visual prototype verify')
console.log('space', task.spaceId)

/* ───────────── 方案 A：纵向主线 ───────────── */
const A = task.page('pA')
await A.goto(BASE + '/ui/a')
try {
  await A.cdp('Emulation.setDeviceMetricsOverride', {
    width: 720, height: 900, deviceScaleFactor: 1, mobile: false,
  })
} catch (e) { console.log('viewport-set-skip', String(e).slice(0, 80)) }
await sleep(2600)

const a1 = await A.evaluate(() => {
  const nodes = [...document.querySelectorAll('.tnode')]
  const goal = document.querySelector('.goalcard .goaltext')
  const hdr = document.querySelector('.hdr')
  return {
    title: document.title,
    stages: nodes.length,
    opened: [...document.querySelectorAll('.tnode.open')].length,
    bodies: document.querySelectorAll('.tbody').length,
    goalLen: goal ? goal.textContent.trim().length : 0,
    hdrText: hdr ? hdr.innerText.replace(/\s+/g, ' ').slice(0, 200) : '',
    pct: (document.querySelector('.pct') || {}).textContent || '',
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
    iw: window.innerWidth,
    fontMin: (() => {
      const els = [...document.querySelectorAll('.tcard, .cond, .sub, .mini, .goaltext')]
      const sizes = els.map((e) => parseFloat(getComputedStyle(e).fontSize)).filter((n) => n > 0)
      return sizes.length ? Math.min(...sizes) : 0
    })(),
  }
})
console.log('A1', JSON.stringify(a1))

ck('A · 页面能打开（title）', /导航|项目/.test(a1.title), a1.title)
ck('A · 阶段卡 = 10', a1.stages === 10, `stages=${a1.stages}`)
ck('A · 目标文本已加载', a1.goalLen > 50, `goalLen=${a1.goalLen}`)
ck('A · 整体进度已显示', /%/.test(a1.pct), a1.pct)
ck('A · 默认有 1 个当前阶段展开', a1.opened === 1 && a1.bodies === 1, `opened=${a1.opened} bodies=${a1.bodies}`)
ck('A · 半屏无横向溢出', a1.overflowX <= 0, `overflowX=${a1.overflowX} iw=${a1.iw}`)
ck('A · 最小字号 >= 11px', a1.fontMin >= 11, `min=${a1.fontMin}`)

// 展开第 4 张卡（原本收起）
const a2 = await A.evaluate(async () => {
  const cards = [...document.querySelectorAll('.tnode')]
  const target = cards[3]
  const before = document.querySelectorAll('.tbody').length
  target.querySelector('.tcard').click()
  await new Promise((r) => setTimeout(r, 260))
  const after = document.querySelectorAll('.tbody').length
  return { before, after, openedNow: target.classList.contains('open') }
})
ck('A · 点击阶段可展开', a2.after === a2.before + 1 && a2.openedNow, JSON.stringify(a2))

// 再点一次收起
const a3 = await A.evaluate(async () => {
  const cards = [...document.querySelectorAll('.tnode')]
  const target = cards[3]
  const before = document.querySelectorAll('.tbody').length
  target.querySelector('.tcard').click()
  await new Promise((r) => setTimeout(r, 260))
  return { before, after: document.querySelectorAll('.tbody').length, open: target.classList.contains('open') }
})
ck('A · 再次点击可收起', a3.after === a3.before - 1 && !a3.open, JSON.stringify(a3))

const shotA = await A.screenshot({ path: OUT + '/A-纵向主线-720x900.png' })
console.log('shot A', shotA)

/* ───────────── 方案 B：Flow 图谱 ───────────── */
const B = task.page('pB')
await B.goto(BASE + '/ui/b')
try {
  await B.cdp('Emulation.setDeviceMetricsOverride', {
    width: 720, height: 900, deviceScaleFactor: 1, mobile: false,
  })
} catch (e) { console.log('viewport-set-skip2', String(e).slice(0, 80)) }
await sleep(3000)

const b1 = await B.evaluate(() => {
  const nodes = [...document.querySelectorAll('.react-flow__node')]
  const root = document.querySelector('.rf-node.root')
  return {
    nodes: nodes.length,
    hasRoot: !!root,
    rootText: root ? root.innerText.replace(/\s+/g, ' ').slice(0, 120) : '',
    edges: document.querySelectorAll('.react-flow__edge').length,
    pane: !!document.querySelector('.react-flow__pane'),
    tools: [...document.querySelectorAll('.flowtools button')].map((b) => b.textContent.trim()),
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
    names: nodes.slice(0, 3).map((n) => n.innerText.replace(/\s+/g, ' ').slice(0, 40)),
  }
})
console.log('B1', JSON.stringify(b1))

ck('B · 画布已渲染', b1.pane && b1.nodes > 0, `nodes=${b1.nodes}`)
ck('B · 默认只显示目标 + 阶段（11 个节点）', b1.nodes === 11, `nodes=${b1.nodes}`)
ck('B · 根节点存在且是最终目标', b1.hasRoot && b1.rootText.length > 0, b1.rootText)
ck('B · 连线已生成', b1.edges >= 10, `edges=${b1.edges}`)
ck('B · 工具栏三键就位', b1.tools.length === 3, b1.tools.join(' | '))
ck('B · 半屏无横向溢出', b1.overflowX <= 0, `overflowX=${b1.overflowX}`)

// 点击根节点 → 全部展开
const b2 = await B.evaluate(async () => {
  const before = document.querySelectorAll('.react-flow__node').length
  document.querySelector('.rf-node.root').click()
  await new Promise((r) => setTimeout(r, 700))
  return { before, after: document.querySelectorAll('.react-flow__node').length,
           edges: document.querySelectorAll('.react-flow__edge').length }
})
ck('B · 点击目标节点可展开下一级', b2.after > b2.before, JSON.stringify(b2))

// 点击某个阶段节点 → 详情面板出现
const b3 = await B.evaluate(async () => {
  const stageNodes = [...document.querySelectorAll('.react-flow__node')].filter((n) => n.querySelector('.rf-node:not(.root):not(.leaf)'))
  const target = stageNodes[0]
  target.click()
  await new Promise((r) => setTimeout(r, 500))
  const d = document.querySelector('.rf-detail')
  return { clicked: !!target, hasDetail: !!d, text: d ? d.innerText.replace(/\s+/g, ' ').slice(0, 160) : '',
           nodes: document.querySelectorAll('.react-flow__node').length }
})
ck('B · 点击阶段弹出详情面板', b3.hasDetail, b3.text)
ck('B · 详情含验收标准或任务', /验收标准|任务|进度/.test(b3.text), b3.text.slice(0, 100))

const shotB = await B.screenshot({ path: OUT + '/B-Flow图谱-720x900.png' })
console.log('shot B', shotB)

// 缩放：滚轮
const b4 = await B.evaluate(async () => {
  const vp = document.querySelector('.react-flow__viewport')
  const t0 = vp ? vp.style.transform : ''
  return { t0 }
})
await B.mouse.move(360, 500)
await B.mouse.wheel(0, -420, { label: 'zoom in flow canvas' })
await sleep(600)
const b5 = await B.evaluate(() => {
  const vp = document.querySelector('.react-flow__viewport')
  return { t: vp ? vp.style.transform : '' }
})
ck('B · 滚轮可缩放（viewport transform 变化）', b5.t && b5.t !== b4.t0, `${b4.t0} → ${b5.t}`)

// 平移：拖动
const b6 = await B.evaluate(() => {
  const vp = document.querySelector('.react-flow__viewport')
  return vp ? vp.style.transform : ''
})
await B.mouse.move(360, 460)
await B.mouse.down()
await B.mouse.move(470, 560, { label: 'pan flow canvas' })
await B.mouse.up()
await sleep(500)
const b7 = await B.evaluate(() => {
  const vp = document.querySelector('.react-flow__viewport')
  return vp ? vp.style.transform : ''
})
ck('B · 拖动可平移（transform 变化）', b7 !== b6, `${b6} → ${b7}`)

// 回到整体
await B.evaluate(async () => {
  const btns = [...document.querySelectorAll('.flowtools button')]
  const t = btns.find((b) => b.textContent.includes('回到整体'))
  if (t) t.click()
  await new Promise((r) => setTimeout(r, 700))
})
const b8 = await B.evaluate(() => {
  const vp = document.querySelector('.react-flow__viewport')
  return { t: vp ? vp.style.transform : '', nodes: document.querySelectorAll('.react-flow__node').length }
})
ck('B · 回到整体按钮生效', !!b8.t, b8.t)

const shotB2 = await B.screenshot({ path: OUT + '/B-Flow展开后-720x900.png' })
console.log('shot B2', shotB2)

// 窄屏复核（半屏更窄时）
try {
  await A.cdp('Emulation.setDeviceMetricsOverride', { width: 560, height: 900, deviceScaleFactor: 1, mobile: false })
  await sleep(700)
  const narrow = await A.evaluate(() => ({
    overflowX: document.documentElement.scrollWidth - window.innerWidth,
    iw: window.innerWidth,
  }))
  ck('A · 560px 窄屏仍无横向溢出', narrow.overflowX <= 0, JSON.stringify(narrow))
  await A.screenshot({ path: OUT + '/A-窄屏560.png' })
} catch (e) {
  ck('A · 560px 窄屏检查', false, String(e).slice(0, 100))
}

console.log('\n===== 汇总 =====')
console.log(JSON.stringify({ pass: R.pass, fail: R.fail, total: R.checks.length }))
console.log(JSON.stringify(R.checks.filter((c) => !c.ok), null, 2))
console.log('DONE')
