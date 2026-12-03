import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ReactFlow, ReactFlowProvider, Background, Controls, Handle, Position, useReactFlow,
} from '@xyflow/react'
import * as dagreNS from '@dagrejs/dagre'

const dagre = dagreNS.default ?? dagreNS

/* ── 项目身份 ──────────────────────────────────────────────────────
   这个页面要同时服务两种入口：
   ① DSH 右侧面板：每次打开都会带上当前对话绑定的 ?project=p-xxxxxxx，
      面板会话绑定变了，iframe 的 URL 就变，页面跟着换项目 —— 绝不串台。
   ② 浏览器直接打开 /ui/a 或 /ui/b（没有参数）：回退到主项目，
      保证独立访问能力不被破坏（任务书 §2.8）。
   只接受 p- 开头的合法 ID，任何异常值一律回退，绝不把陌生参数拼进 API 路径。 */
const DEFAULT_PID = 'p-b0e5dcc0'
function readProject() {
  try {
    const raw = new URLSearchParams(window.location.search).get('project') || ''
    const p = raw.trim()
    if (/^p-[A-Za-z0-9]{4,32}$/.test(p)) return p
  } catch { /* 无 URLSearchParams 或查询串异常时走回退 */ }
  return DEFAULT_PID
}
const PID = readProject()
const API = `/api/public/projects/${PID}`

const VIEWS = {
  a: { key: 'a', path: '/ui/a', label: '方案 A · 纵向主线' },
  b: { key: 'b', path: '/ui/b', label: '方案 B · Flow 图谱' },
}

const STATUS_CN = { DONE: '已完成', ACTIVE: '进行中', BLOCKED: '阻塞', INBOX: '待办', PENDING: '待确认' }

/* ───────────────────────── 数据层 ───────────────────────── */
function useNavData() {
  const [state, setState] = useState({ loading: true, err: '', full: null, roadmap: null, status: null })

  const load = useCallback(async () => {
    try {
      const [full, roadmap, status] = await Promise.all([
        fetch(API, { cache: 'no-store' }).then((r) => r.json()),
        fetch(`${API}/roadmap`, { cache: 'no-store' }).then((r) => r.json()),
        fetch(`${API}/status`, { cache: 'no-store' }).then((r) => r.json()),
      ])
      setState({ loading: false, err: '', full, roadmap, status })
    } catch (e) {
      setState((s) => ({ ...s, loading: false, err: String(e && e.message ? e.message : e) }))
    }
  }, [])

  useEffect(() => { load() }, [load])
  return { ...state, reload: load }
}

// 把阶段与任务合并成统一结构（stage_no 是 0 基数，与 current_stage 同口径）
function buildStages(roadmap, full) {
  const stages = (roadmap && roadmap.stages) || (full && full.stage_plan) || []
  const tasks = (full && full.tasks_brief) || []
  return stages.map((s, i) => {
    const pct = Number(s.pct || 0)
    return {
      idx: i,
      no: i + 1,
      name: s.name || `阶段 ${i + 1}`,
      cond: s.cond || '',
      weight: s.weight ?? 1,
      pct,
      done: pct >= 99.99,
      tasks: tasks.filter((t) => Number(t.stage_no) === i),
    }
  })
}

/* ───────────────────────── 公共头 ───────────────────────── */
function Header({ view, onView, full, status }) {
  const fresh = status && status.freshness
  const overall = full ? Number(full.overall || 0) : 0
  const stale = fresh && fresh.stale
  return (
    <header className="hdr">
      <div className="hdr-title">
        <b>{(full && full.name) || '项目导航'}</b>
        <span>{(full && full.id) || PID}</span>
      </div>
      {full && <span className="chip acc">目标 {full.goal_version} · 路线图 {full.roadmap_version} · r{full.revision}</span>}
      <span className={`chip ${stale ? 'warn' : 'ok'}`}>
        {stale ? `数据过期 ${fmtH(fresh.age_hours)}` : `数据新鲜 · ${fmtH(fresh && fresh.age_hours)}前`}
      </span>
      <span className="chip">整体 {overall.toFixed(1)}%</span>
      {(status && status.blockers && status.blockers.length > 0) ? (
        <span className="chip bad">阻塞 {status.blockers.length}</span>
      ) : (
        <span className="chip ok">无阻塞</span>
      )}
      <span className="spacer" />
      <div className="switch" role="tablist">
        {Object.values(VIEWS).map((v) => (
          <button key={v.key} className={view === v.key ? 'on' : ''} onClick={() => onView(v.key)}>{v.label}</button>
        ))}
      </div>
    </header>
  )
}

function fmtH(h) {
  const n = Number(h || 0)
  if (!isFinite(n)) return '—'
  if (n < 1) return `${Math.round(n * 60)} 分钟`
  if (n < 24) return `${n.toFixed(1)} 小时`
  return `${(n / 24).toFixed(1)} 天`
}

function GoalCard({ full, status }) {
  const [open, setOpen] = useState(false)
  const overall = full ? Number(full.overall || 0) : 0
  const stage = full ? Number(full.current_stage || 0) : 0
  const nxt = status && status.next_action
  return (
    <section className="goalcard">
      <h1>
        最终目标
        <span className="chip acc" style={{ marginLeft: 8 }}>🔒 已锁定 {full ? full.goal_version : ''}</span>
      </h1>
      <div className={`goaltext ${open ? 'open' : ''}`}>{(full && full.goal) || '（未提供目标文本）'}</div>
      <button className="btn-link" onClick={() => setOpen(!open)}>{open ? '收起' : '展开全文'}</button>

      <div className="goalrow">
        <span className="pct">{overall.toFixed(1)}%</span>
        <div style={{ flex: '1 1 220px', minWidth: 160 }}>
          <div className="bar"><i style={{ width: `${Math.max(0, Math.min(100, overall))}%` }} /></div>
          <div className="mini" style={{ marginTop: 5 }}>
            当前第 {stage + 1} 阶段
            {nxt ? ` · 下一步：${truncate(nxt, 64)}` : ''}
          </div>
        </div>
      </div>
    </section>
  )
}

function truncate(s, n) {
  const t = String(s || '')
  return t.length > n ? t.slice(0, n - 1) + '…' : t
}

/* ───────────────────────── 方案 A：纵向主线 ───────────────────────── */
function ViewA({ stages, full, status }) {
  const [open, setOpen] = useState(() => {
    const cur = Number((full && full.current_stage) ?? 0)
    const m = {}; m[cur] = true; return m
  })
  const cur = Number((full && full.current_stage) ?? 0)

  return (
    <>
      <GoalCard full={full} status={status} />
      <div className="timeline">
        {stages.map((s) => {
          const isOpen = !!open[s.idx]
          const cls = s.done ? 'done' : s.idx === cur ? 'cur' : 'todo'
          return (
            <div key={s.idx} className={`tnode ${cls} ${isOpen ? 'open' : ''}`}>
              <div className="tcard" onClick={() => setOpen((o) => ({ ...o, [s.idx]: !o[s.idx] }))}>
                <div className="thead">
                  <span className="no">{s.no}</span>
                  <span className="nm" title={s.name}>{s.name}</span>
                  <span className="pv">{s.pct.toFixed(0)}%</span>
                  <span className="arrow">▶</span>
                </div>
                <div className="tbar"><div className="bar sm"><i style={{ width: `${clamp(s.pct)}%` }} /></div></div>

                {isOpen && (
                  <div className="tbody" onClick={(e) => e.stopPropagation()}>
                    {s.cond && <div className="cond"><b>验收标准：</b>{s.cond}</div>}
                    {s.tasks.length === 0 ? (
                      <div className="mini" style={{ color: 'var(--text-3)' }}>该阶段暂无已挂载任务</div>
                    ) : (
                      <div className="subs">
                        {s.tasks.map((t) => (
                          <div className="sub" key={t.id} title={t.title}>
                            <span className={`dot ${t.status}`} />
                            <span className="t">{t.title}</span>
                            <span className="st">{STATUS_CN[t.status] || t.status}{t.progress ? ` ${t.progress}%` : ''}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          )
        })}
      </div>
      <PendingBlock status={status} />
    </>
  )
}

function clamp(n) { return Math.max(0, Math.min(100, Number(n) || 0)) }

function PendingBlock({ status }) {
  const pd = (status && status.pending_decisions) || []
  const bl = (status && status.blockers) || []
  if (!pd.length && !bl.length) return null
  return (
    <section style={{ margin: '0 16px 18px', padding: '12px 14px', border: '1px solid var(--line)', borderRadius: 12, background: 'var(--bg-2)' }}>
      {bl.length > 0 && (
        <>
          <div className="mini" style={{ color: 'var(--rose)', marginBottom: 6 }}>阻塞 {bl.length}</div>
          <div className="subs" style={{ marginBottom: 10 }}>
            {bl.map((b, i) => <div className="sub" key={i}><span className="dot BLOCKED" /><span className="t">{String(b)}</span></div>)}
          </div>
        </>
      )}
      {pd.length > 0 && (
        <>
          <div className="mini" style={{ color: 'var(--amber)', marginBottom: 6 }}>待你拍板 {pd.length}</div>
          <div className="subs">
            {pd.map((b, i) => <div className="sub" key={i}><span className="dot INBOX" /><span className="t">{String(b)}</span></div>)}
          </div>
        </>
      )}
    </section>
  )
}

/* ───────────────────────── 方案 B：Flow 图谱 ───────────────────────── */
function NavNode({ data }) {
  return (
    <div className={`rf-node ${data.kind || ''}`}>
      <Handle type="target" position={Position.Left} className="rf-handle" />
      {data.kicker && <div className="k">{data.kicker}</div>}
      <div className="n">
        {data.label}
        {data.status && <span className={`badge ${data.status}`}>{STATUS_CN[data.status] || data.status}</span>}
      </div>
      {data.meta && <div className="m">{data.meta}</div>}
      <Handle type="source" position={Position.Right} className="rf-handle" />
    </div>
  )
}
const nodeTypes = { nav: NavNode }

const SIZE = { root: [250, 74], stage: [204, 66], leaf: [186, 54] }

function buildGraph(stages, full, expanded) {
  const nodes = []
  const edges = []
  const overall = full ? Number(full.overall || 0) : 0
  const cur = Number((full && full.current_stage) ?? 0)

  nodes.push({
    id: 'root', type: 'nav',
    data: { kind: 'root', kicker: '最终目标 · 已锁定', label: (full && full.name) || '项目', meta: `整体 ${overall.toFixed(1)}% · 第 ${cur + 1} / ${stages.length} 阶段` },
    position: { x: 0, y: 0 }, width: SIZE.root[0], height: SIZE.root[1],
  })

  stages.forEach((s) => {
    const sid = `s-${s.idx}`
    const cls = s.done ? 'done' : s.idx === cur ? 'cur' : ''
    nodes.push({
      id: sid, type: 'nav',
      data: { kind: cls, kicker: `阶段 ${s.no}`, label: truncate(s.name, 22), meta: `${s.pct.toFixed(0)}% · ${s.tasks.length} 项任务` },
      position: { x: 0, y: 0 }, width: SIZE.stage[0], height: SIZE.stage[1],
    })
    edges.push({ id: `e-root-${sid}`, source: 'root', target: sid, type: 'smoothstep' })

    if (expanded[s.idx]) {
      s.tasks.forEach((t) => {
        const tid = `t-${t.id}`
        nodes.push({
          id: tid, type: 'nav',
          data: { kind: 'leaf', label: truncate(t.title, 24), status: t.status },
          position: { x: 0, y: 0 }, width: SIZE.leaf[0], height: SIZE.leaf[1],
        })
        edges.push({ id: `e-${sid}-${tid}`, source: sid, target: tid, type: 'smoothstep', style: { stroke: '#2b3949', strokeDasharray: '4 4' } })
      })
    }
  })
  return layout(nodes, edges)
}

function layout(nodes, edges) {
  const g = new dagre.graphlib.Graph()
  // 半屏（宽 560–900px）优先：LR 让 10 个阶段纵向排布，
  // 宽度只占 root+阶段两列（约 500px），缩放接近 1；用 TB 会让 10 个阶段横排 2200px 宽，
  // fitView 被压到 minZoom 0.25，文字小到不可读（2026-10-25 实测）。
  g.setGraph({ rankdir: 'LR', nodesep: 14, ranksep: 50, marginx: 12, marginy: 12 })
  g.setDefaultEdgeLabel(() => ({}))
  nodes.forEach((n) => g.setNode(n.id, { width: n.width || 190, height: n.height || 60 }))
  edges.forEach((e) => g.setEdge(e.source, e.target))
  dagre.layout(g)
  const out = nodes.map((n) => {
    const p = g.node(n.id)
    if (!p) return n
    return { ...n, position: { x: Math.round(p.x - p.width / 2), y: Math.round(p.y - p.height / 2) } }
  })
  return { nodes: out, edges }
}

function FlowInner({ stages, full }) {
  const cur = Number((full && full.current_stage) ?? 0)
  const [expanded, setExpanded] = useState(() => { const m = {}; m[cur] = true; return m })
  const [detail, setDetail] = useState(null)
  const [dense, setDense] = useState(true)   // true = 只显示目标 + 阶段（默认按任务书要求）
  const { fitView } = useReactFlow()
  const wrapRef = useRef(null)

  const graph = useMemo(() => {
    const eff = dense ? {} : adjustedExpanded(expanded, stages)
    return buildGraph(stages, full, eff)
  }, [stages, full, expanded, dense])

  // 尺寸变化后自动重排一次（半屏 ↔ 全屏）
  useEffect(() => {
    const t = setTimeout(() => { try { fitView({ padding: 0.08, duration: 320 }) } catch {} }, 60)
    return () => clearTimeout(t)
  }, [graph, fitView])

  const onNodeClick = useCallback((_e, node) => {
    if (node.id === 'root') {
      setDense(false)
      setExpanded(Object.fromEntries(stages.map((s) => [s.idx, true])))
      return
    }
    if (node.id.startsWith('s-')) {
      const idx = Number(node.id.slice(2))
      const s = stages[idx]
      setDense(false)
      setExpanded((m) => ({ ...m, [idx]: !m[idx] }))
      setDetail({ kind: 'stage', s })
      return
    }
    if (node.id.startsWith('t-')) {
      const tid = node.id.slice(2)
      for (const s of stages) {
        const t = s.tasks.find((x) => x.id === tid)
        if (t) { setDetail({ kind: 'task', s, t }); break }
      }
    }
  }, [stages])

  const allOpen = () => { setDense(false); setExpanded(Object.fromEntries(stages.map((s) => [s.idx, true]))) ; setTimeout(() => fitView({ padding: .08, duration: 320 }), 80) }
  const allClosed = () => { setDense(true); setExpanded({}) ; setTimeout(() => fitView({ padding: .08, duration: 320 }), 80) }

  return (
    <div className="flowwrap" ref={wrapRef}>
      <div className="flowtools">
        <button onClick={allOpen}>全部展开</button>
        <button onClick={allClosed} className={dense ? 'on' : ''}>只看阶段</button>
        <button onClick={() => fitView({ padding: 0.08, duration: 320 })}>回到整体</button>
      </div>

      <ReactFlow
        nodes={graph.nodes}
        edges={graph.edges}
        nodeTypes={nodeTypes}
        onNodeClick={onNodeClick}
        fitView
        minZoom={0.25}
        maxZoom={1.8}
        proOptions={{ hideAttribution: true }}
        nodesDraggable
        nodesConnectable={false}
        elementsSelectable
      >
        <Background color="#1b2534" gap={22} size={1} />
        <Controls showInteractive={false} position="bottom-left" />
      </ReactFlow>

      {detail && (
        <div className="rf-detail">
          <button className="x" onClick={() => setDetail(null)}>✕</button>
          {detail.kind === 'stage' ? (
            <>
              <h3>阶段 {detail.s.no} · {detail.s.name}</h3>
              <div className="dt">进度 {detail.s.pct.toFixed(0)}%{detail.s.done ? '（已完成）' : ''}</div>
              {detail.s.cond && <div className="dt"><b style={{ color: 'var(--text)' }}>验收标准</b><br />{detail.s.cond}</div>}
              <div className="dt">
                <b style={{ color: 'var(--text)' }}>任务 {detail.s.tasks.length}</b>
                {detail.s.tasks.length === 0 && <div className="mini">该阶段暂无已挂载任务</div>}
                {detail.s.tasks.map((t) => (
                  <div className="sub" key={t.id} style={{ marginTop: 5 }}>
                    <span className={`dot ${t.status}`} /><span className="t">{t.title}</span>
                    <span className="st">{STATUS_CN[t.status] || t.status}</span>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <>
              <h3>{detail.t.title}</h3>
              <div className="dt">状态 {STATUS_CN[detail.t.status] || detail.t.status} · 进度 {detail.t.progress || 0}%</div>
              <div className="dt">所属阶段 {detail.s.no} · {detail.s.name}</div>
              {detail.t.blocked && <div className="dt" style={{ color: 'var(--rose)' }}>阻塞：{detail.t.blocked}</div>}
              <div className="dt mini">任务 ID {detail.t.id}</div>
            </>
          )}
        </div>
      )}
    </div>
  )
}

// 只在 dense=false 时使用真实 expanded；dense=true 时强制清空
function adjustedExpanded(expanded, stages) {
  return expanded || {}
}

function ViewB({ stages, full }) {
  return (
    <ReactFlowProvider>
      <FlowInner stages={stages} full={full} />
    </ReactFlowProvider>
  )
}

/* ───────────────────────── 外壳 ───────────────────────── */
function readView() {
  const p = (window.location.pathname || '').replace(/\/+$/, '')
  if (p.endsWith('/b')) return 'b'
  if (p.endsWith('/a')) return 'a'
  return 'a'
}

export default function App() {
  const nav = useNavData()
  const [view, setView] = useState(readView)

  const onView = useCallback((k) => {
    setView(k)
    // 换视图必须保留 ?project=，否则从 B 切到 A 会掉回主项目
    try { window.history.pushState({}, '', VIEWS[k].path + (window.location.search || '')) } catch {}
  }, [])

  useEffect(() => {
    const onPop = () => setView(readView())
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])

  if (nav.loading) return <div className="empty">正在读取项目数据…</div>
  if (nav.err) {
    return (
      <>
        <Header view={view} onView={onView} full={null} status={null} />
        <div className="errbox">
          读取项目数据失败：{nav.err}
          <div className="mini" style={{ marginTop: 8 }}>接口：{API}（<button className="btn-link" onClick={nav.reload}>重试</button>）</div>
        </div>
      </>
    )
  }

  const stages = buildStages(nav.roadmap, nav.full)

  return (
    <div className="app">
      <Header view={view} onView={onView} full={nav.full} status={nav.status} />
      {view === 'a'
        ? <ViewA stages={stages} full={nav.full} status={nav.status} />
        : <ViewB stages={stages} full={nav.full} />}
      {view === 'a' && (
        <footer className="foot">
          <span>数据源 <b>{API}</b></span>
          <span>修订 <b>r{nav.full.revision}</b></span>
          <span>生成 <b>{fmtTime(nav.full.generated_at)}</b></span>
          <span>任务 <b>{nav.full.tasks_total}</b>（待确认 {nav.full.tasks_pending_confirm}）</span>
          <span className="spacer" />
          <button className="btn-link" onClick={nav.reload}>刷新</button>
        </footer>
      )}
    </div>
  )
}

function fmtTime(s) {
  if (!s) return '—'
  const t = String(s).replace('T', ' ').slice(0, 16)
  return t
}
