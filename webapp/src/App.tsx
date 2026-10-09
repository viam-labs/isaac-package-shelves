import { useEffect, useMemo, useRef, useState } from 'react';
import { CameraClient, StreamClient, type RobotClient } from '@viamrobotics/sdk';
import { hierarchy, tree as d3tree } from 'd3-hierarchy';
import { connect, discoverCreds, Mailroom, type Json } from './viam';

interface TreeNode { id: string; name: string; kind: string; children: TreeNode[] }
interface Ev { seq: number; t: number; leaf: string; ok: boolean; reason: string; s?: number; candidate?: string; evidence?: Json }

const STATE_LABEL: Record<string, string> = {
  idle: 'Idle', running: 'Running', pausing: 'Pausing…', paused: 'Paused', stopping: 'Stopping…', error: 'Error',
};

export function App() {
  const [robot, setRobot] = useState<RobotClient | null>(null);
  const [connErr, setConnErr] = useState('');
  const mr = useMemo(() => (robot ? new Mailroom(robot) : null), [robot]);

  useEffect(() => {
    const c = discoverCreds();
    if (!c) { setConnErr('No machine credentials: open this as a Viam app, or set VITE_HOST / VITE_API_KEY_ID / VITE_API_KEY in webapp/.env.local'); return; }
    connect(c).then(setRobot).catch((e) => setConnErr(String(e)));
  }, []);

  const s = usePoll(mr);

  return (
    <div className="page">
      <Header s={s} mr={mr} conn={robot ? 'connected' : connErr ? 'error' : 'connecting'} />
      {connErr && <div className="banner error">{connErr}</div>}
      {s.pollErr && <div className="banner error">mailroom service: {s.pollErr}</div>}
      <div className="grid top">
        <Now s={s} />
        <CameraPanel robot={robot} />
      </div>
      <section className="card">
        <h2>Behavior tree {s.status?.sweep_id ? <span className="muted">sweep {s.status.sweep_id}</span> : null}</h2>
        {s.tree ? <TreeView root={s.tree} statuses={s.status?.statuses ?? {}} tip={s.status?.tip} />
          : <p className="muted">No sweep has run since the service started. Press Sweep.</p>}
      </section>
      <div className="grid bottom">
        <Packages mr={mr} version={s.status?.registry_version} />
        <Events events={s.events} posts={s.posts} />
      </div>
    </div>
  );
}

// --- polling ------------------------------------------------------------------------------

function usePoll(mr: Mailroom | null) {
  const [status, setStatus] = useState<Json | null>(null);
  const [tree, setTree] = useState<TreeNode | null>(null);
  const [events, setEvents] = useState<Ev[]>([]);
  const [posts, setPosts] = useState<string[]>([]);
  const [pollErr, setPollErr] = useState('');
  const since = useRef<number | null>(null);
  const treeVersion = useRef<number | null>(null);

  useEffect(() => {
    if (!mr) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      let busy = false;
      try {
        // first poll: the last 200 events; afterwards, only new ones
        const p = await mr.cmd('poll', { since: since.current ?? -1, tree_version: treeVersion.current ?? -1 });
        if (since.current === null) since.current = Math.max(0, p.event_seq - 200);
        if (p.events?.length) {
          setEvents((old) => [...p.events.slice().reverse(), ...old].slice(0, 500));
          since.current = p.events[p.events.length - 1].seq + 1;
        } else since.current = p.event_seq;
        if (p.tree) { setTree(p.tree); treeVersion.current = p.tree_version; }
        setStatus(p);
        busy = ['running', 'pausing', 'stopping'].includes(p.state);
        const q = await mr.cmd('posts', { since: 0 });
        setPosts(q.posts.slice().reverse());
        setPollErr('');
      } catch (e) { setPollErr(String(e)); }
      if (alive) timer = setTimeout(tick, busy ? 250 : 1000);
    };
    tick();
    return () => { alive = false; clearTimeout(timer); };
  }, [mr]);
  return { status, tree, events, posts, pollErr };
}

// --- header + controls ---------------------------------------------------------------------

function Header({ s, mr, conn }: { s: ReturnType<typeof usePoll>; mr: Mailroom | null; conn: string }) {
  const st: string = s.status?.state ?? 'unknown';
  const [msg, setMsg] = useState('');
  const run = async (c: string) => {
    if (!mr) return;
    try { const r = await mr.cmd(c); setMsg(r.ok ? '' : `${c}: ${r.reason}`); }
    catch (e) { setMsg(`${c}: ${e}`); }
  };
  const can = (c: string) => ({
    start: st === 'idle' || st === 'error', pause: st === 'running', resume: st === 'paused' || st === 'pausing',
    step: st === 'paused', stop: ['running', 'pausing', 'paused'].includes(st),
  } as Record<string, boolean>)[c];
  return (
    <header className="header card">
      <div className="title">
        <h1>Mailroom</h1>
        <span className={`badge st-${st}`}>{STATE_LABEL[st] ?? st}</span>
        <span className="muted">{conn}</span>
        <span className="pill">Slack: dry run</span>
        {s.status?.ground_truth?.length > 0 && (
          <span className="badge gt" title="Candidates come from the simulator's manifest, not the vision models">
            GROUND TRUTH: {s.status.ground_truth.join(' + ')}
          </span>)}
      </div>
      <div className="controls">
        {(['start', 'pause', 'resume', 'step', 'stop'] as const).map((c) => (
          <button key={c} className={c === 'stop' ? 'danger' : c === 'start' ? 'primary' : ''}
            disabled={!mr || !can(c)} onClick={() => run(c)}>
            {c === 'start' ? 'Sweep' : c[0].toUpperCase() + c.slice(1)}
          </button>
        ))}
      </div>
      {(msg || s.status?.last_error) && <div className="muted small">{msg || `last: ${s.status.last_error}`}</div>}
    </header>
  );
}

// --- now / next ----------------------------------------------------------------------------

function Now({ s }: { s: ReturnType<typeof usePoll> }) {
  const p = s.status;
  if (!p) return <section className="card"><h2>Now</h2><p className="muted">waiting for the service…</p></section>;
  const cur = p.current;
  const st = p.stats ?? {};
  const prog = p.progress;
  return (
    <section className="card">
      <h2>Now</h2>
      {cur?.leaf ? (
        <p className="now"><b>{cur.leaf}</b> <span className="muted">{p.state === 'paused' ? 'waiting (paused)' : `${cur.elapsed_s?.toFixed(1)} s`}</span>
          {cur.candidate && <><br /><span className="muted">package</span> {cur.candidate}</>}</p>
      ) : <p className="muted">{p.result ? `last sweep: ${p.result}` : 'nothing running'}</p>}
      {p.next_ok?.length > 0 && <p><span className="muted">next if it succeeds:</span> {p.next_ok.join(' → ')}</p>}
      {p.next_else?.length > 0 && <p><span className="muted">if it fails:</span> {p.next_else.join(' → ')}</p>}
      {prog && (
        <div className="progress">
          <Bar label="viewpoints" v={prog.viewpoints} />
          <Bar label="packages" v={prog.packages} />
        </div>
      )}
      <div className="stats">
        {['notified', 'known', 'already_notified', 'escalated_not_visible', 'escalated_unreadable',
          'escalated_low_confidence', 'escalated_unreachable', 'viewpoints_unreachable']
          .filter((k) => st[k]).map((k) => <span key={k} className="stat"><b>{st[k]}</b> {k.replace(/_/g, ' ')}</span>)}
      </div>
    </section>
  );
}

function Bar({ label, v }: { label: string; v: [number, number] }) {
  const pct = v[1] ? (100 * v[0]) / v[1] : 0;
  return (
    <div className="bar"><span>{label} {v[0]}/{v[1]}</span><div className="track"><div style={{ width: `${pct}%` }} /></div></div>
  );
}

// --- camera --------------------------------------------------------------------------------

const CAMERAS = ['mailroom-view', 'wrist-cam', 'overview-cam', 'photo-hero'];

function CameraPanel({ robot }: { robot: RobotClient | null }) {
  return (
    <section className="card camera">
      <div className="cams">
        <CameraPane robot={robot} initial="mailroom-view" />
        <CameraPane robot={robot} initial="wrist-cam" />
      </div>
      <p className="muted small">mailroom-view: the frame the robot last used, with what it found and read (drawn by the service). wrist-cam: live.</p>
    </section>
  );
}

function CameraPane({ robot, initial }: { robot: RobotClient | null; initial: string }) {
  const [name, setName] = useState(initial);
  const video = useRef<HTMLVideoElement>(null);
  const [still, setStill] = useState<string | null>(null);
  const [mode, setMode] = useState('');

  useEffect(() => {
    if (!robot) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const streams = new StreamClient(robot);
    const poll = async () => {          // fallback: a still every 500 ms
      try {
        const r = await new CameraClient(robot, name).getImages();
        const img = r.images[0];
        if (img && alive) {
          const url = URL.createObjectURL(new Blob([img.image as BlobPart], { type: img.mimeType || 'image/jpeg' }));
          setStill((old) => { if (old) URL.revokeObjectURL(old); return url; });
        }
      } catch { /* keep the last frame */ }
      if (alive) timer = setTimeout(poll, 500);
    };
    streams.getStream(name).then((ms) => {
      if (!alive) return;
      if (video.current) { video.current.srcObject = ms; setMode('live'); }
    }).catch(() => { setMode('stills'); poll(); });
    return () => { alive = false; clearTimeout(timer); streams.remove(name).catch(() => {}); };
  }, [robot, name]);

  return (
    <div>
      <h2>
        <select value={name} onChange={(e) => { setStill(null); setMode(''); setName(e.target.value); }}>
          {CAMERAS.map((c) => <option key={c}>{c}</option>)}
        </select>
        <span className="muted small">{mode}</span>
      </h2>
      {mode === 'stills' ? (still ? <img src={still} alt={name} /> : <p className="muted">no image</p>)
        : <video ref={video} autoPlay muted playsInline />}
    </div>
  );
}

// --- tree ----------------------------------------------------------------------------------

const DX = 30, DY = 170;

function TreeView({ root, statuses, tip }: { root: TreeNode; statuses: Record<string, string>; tip?: string }) {
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const layout = useMemo(() => {
    const h = hierarchy(root, (d) => (hidden.has(d.id) ? null : d.children));
    const t = d3tree<TreeNode>().nodeSize([DX, DY])(h);
    let x0 = Infinity, x1 = -Infinity, y1 = 0;
    t.each((n) => { x0 = Math.min(x0, n.x); x1 = Math.max(x1, n.x); y1 = Math.max(y1, n.y); });
    return { t, x0, x1, y1 };
  }, [root, hidden]);
  const { t, x0, x1, y1 } = layout;
  const w = y1 + DY + 20, h = x1 - x0 + DX * 2;
  const toggle = (id: string) => setHidden((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  return (
    <div className="treewrap">
      <svg width={w} height={h} viewBox={`-10 ${x0 - DX} ${w} ${h}`}>
        {t.links().map((l, i) => (
          <path key={i} className="link" d={`M${l.source.y + 140},${l.source.x} C${l.source.y + 155},${l.source.x} ${l.target.y - 15},${l.target.x} ${l.target.y},${l.target.x}`} />
        ))}
        {t.descendants().map((n) => {
          const st = statuses[n.data.id] ?? 'INVALID';
          const composite = n.data.children.length > 0;
          return (
            <g key={n.data.id} transform={`translate(${n.y},${n.x})`} onClick={() => composite && toggle(n.data.id)}
              className={`node s-${st} ${n.data.id === tip ? 'tip' : ''} ${composite ? 'composite' : ''}`}>
              <title>{`${n.data.kind}: ${n.data.name} (${st})`}</title>
              <rect x={0} y={-11} width={140} height={22} rx={composite ? 11 : 4} />
              <text x={8} y={4}>{(hidden.has(n.data.id) ? '▸ ' : '') + short(n.data)}</text>
            </g>
          );
        })}
      </svg>
      <div className="legend small">
        <span className="s-RUNNING">running</span><span className="s-SUCCESS">succeeded</span>
        <span className="s-FAILURE">failed</span><span className="s-INVALID">not run</span>
        <span className="muted">click a composite to fold it</span>
      </div>
    </div>
  );
}

function short(n: TreeNode) {
  const tag = n.kind === 'Sequence' ? '→ ' : n.kind === 'Selector' ? '? ' : n.kind === 'Cursor' ? '⟳ ' : '';
  const s = tag + n.name;
  return s.length > 21 ? s.slice(0, 20) + '…' : s;
}

// --- packages ------------------------------------------------------------------------------

const FILTERS = ['all', 'notified', 'escalated', 'unreachable', 'picked_up'];

function Packages({ mr, version }: { mr: Mailroom | null; version?: number }) {
  const [rows, setRows] = useState<Json[]>([]);
  const [filter, setFilter] = useState('all');
  const [q, setQ] = useState('');
  useEffect(() => {
    if (!mr || version === undefined) return;
    mr.cmd('packages').then((r) => setRows(r.packages)).catch(() => {});
  }, [mr, version]);
  const shown = rows.filter((r) => (filter === 'all' || r.status === filter)
    && (!q || JSON.stringify([r.recipient, r.tracking, r.shelf]).toLowerCase().includes(q.toLowerCase())));
  return (
    <section className="card">
      <h2>Packages <span className="muted">{rows.length}</span></h2>
      <div className="filters">
        {FILTERS.map((f) => <button key={f} className={f === filter ? 'on' : ''} onClick={() => setFilter(f)}>{f.replace('_', ' ')}</button>)}
        <input placeholder="search" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="scroll">
        <table>
          <thead><tr><th>status</th><th>recipient</th><th>tracking</th><th>place</th><th>updated</th></tr></thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.key}>
                <td><span className={`chip c-${r.status}`}>{r.status.replace('_', ' ')}</span>{r.reason && <span className="muted small"> {r.reason.replace(/_/g, ' ')}</span>}</td>
                <td>{r.recipient || <span className="muted">?</span>}</td>
                <td className="mono">{r.tracking || '—'}</td>
                <td>{r.shelf} L{r.level} bay {r.bay}</td>
                <td className="muted">{ago(r.updated_at)}</td>
              </tr>
            ))}
            {!shown.length && <tr><td colSpan={5} className="muted">none</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  );
}

// --- events --------------------------------------------------------------------------------

function Events({ events, posts }: { events: Ev[]; posts: string[] }) {
  const [tab, setTab] = useState<'events' | 'posts'>('events');
  const [failsOnly, setFailsOnly] = useState(false);
  const shown = events.filter((e) => !failsOnly || !e.ok);
  return (
    <section className="card">
      <h2>
        <button className={tab === 'events' ? 'on' : ''} onClick={() => setTab('events')}>Events</button>
        <button className={tab === 'posts' ? 'on' : ''} onClick={() => setTab('posts')}>Slack (dry run) {posts.length}</button>
        {tab === 'events' && <label className="small"><input type="checkbox" checked={failsOnly} onChange={(e) => setFailsOnly(e.target.checked)} /> failures only</label>}
      </h2>
      <div className="scroll">
        {tab === 'events' ? (
          <table>
            <tbody>
              {shown.map((e) => (
                <tr key={e.seq} className={e.ok ? '' : 'fail'}>
                  <td className="muted mono">{new Date(e.t * 1000).toLocaleTimeString()}</td>
                  <td><b>{e.leaf}</b></td>
                  <td>{e.ok ? 'ok' : e.reason || 'failed'}</td>
                  <td className="muted">{e.candidate ?? ''}</td>
                  <td className="muted small">{e.evidence ? brief(e.evidence) : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <ul className="posts">{posts.map((p, i) => <li key={i}>{p.split('\n').map((l, j) => <div key={j}>{l}</div>)}</li>)}</ul>
        )}
      </div>
    </section>
  );
}

function brief(ev: Json): string {
  const s = Object.entries(ev).filter(([k]) => k !== 'position_mm').map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' ');
  return s.length > 90 ? s.slice(0, 89) + '…' : s;
}

function ago(t: number): string {
  const s = Date.now() / 1000 - t;
  return s < 60 ? `${Math.round(s)} s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
}
