import { useCallback, useEffect, useRef, useState } from 'react'
import { Chip, Icon } from './components/ui.jsx'
import { href } from './lib/router.js'
import './styles/chat.css'

const API = '/api/tender-chat'
const CONV_KEY = 'tender-desk-chat-conversation'
const EXAMPLES = [
  'Bihar road works, live',
  'Maharashtra website development tender, live only',
  'Core banking tender for co-operative banks',
]

async function call(url, options) {
  const r = await fetch(url, options)
  const body = await r.json().catch(() => ({}))
  if (!r.ok) {
    const err = new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${r.status})`)
    err.status = r.status
    err.body = body
    throw err
  }
  return body
}

const post = (url, payload) => call(url, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: payload === undefined ? undefined : JSON.stringify(payload),
})

function remember(id) {
  try { if (id) window.localStorage.setItem(CONV_KEY, id); else window.localStorage.removeItem(CONV_KEY) } catch { /* not kept */ }
}
function remembered() {
  try { return window.localStorage.getItem(CONV_KEY) } catch { return null }
}

/** Assistant text: paragraphs, light markdown removed, TDR ids set in mono. */
function Reply({ text }) {
  const clean = String(text || '').replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#+\s*/gm, '')
  return clean.split(/\n{2,}/).filter((p) => p.trim()).map((para, i) => (
    <p key={i} className="chat-para">
      {para.split(/(\b\d{8}\b)/).map((part, j) => (/^\d{8}$/.test(part) ? <span key={j} className="chat-tdr">{part}</span> : part))}
    </p>
  ))
}

/** The searches behind an answer, one quiet line each: what TenderDetail was actually asked. */
function Trail({ steps, running }) {
  if (!steps?.length && !running) return null
  return (
    <ol className="chat-trail" aria-label="What the assistant did">
      {(steps || []).map((s, i) => (
        <li key={i} className={`chat-trail-step kind-${s.kind || 'info'}`}>
          <Icon name={s.kind === 'search' ? 'search' : s.kind === 'propose' ? 'plus' : s.kind === 'error' ? 'alert' : 'doc'} size={13} />
          <span>{s.text}</span>
        </li>
      ))}
      {running && <li className="chat-trail-step is-working"><span className="chat-dots" aria-hidden="true"><i /><i /><i /></span><span>Working…</span></li>}
    </ol>
  )
}

function money(v) {
  return v && String(v).trim() ? String(v).trim() : null
}

function NoticeDetails({ notice }) {
  const rows = [
    ['Tender value', money(notice.value)], ['EMD', money(notice.emd)], ['Document fee', money(notice.doc_fee)],
    ['Tender no.', notice.tender_no], ['Published', notice.publish_date], ['Bid due', notice.deadline],
    ['Opening', notice.opening_date], ['Category', notice.category],
  ].filter(([, v]) => v)
  return (
    <div className="tc-notice">
      <dl className="tc-notice-kv">
        {rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
        {!money(notice.value) && !money(notice.emd) && (
          <div><dt>Value and EMD</dt><dd className="muted">Given only in the tender document</dd></div>
        )}
      </dl>
      <div className="tc-files">
        <div className="tc-files-head">{notice.files?.length ? `${notice.files.length} ${notice.files.length === 1 ? 'file' : 'files'} on the notice` : 'No files listed on the notice'}</div>
        {notice.files?.length > 0 && (
          <ul>
            {notice.files.map((f, i) => (
              <li key={i}><Icon name="file" size={13} /><span className="tc-file-name">{f.name}</span>{f.description && <span className="tc-file-desc">{f.description}</span>}</li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

function ImportState({ state }) {
  if (!state) return null
  if (state.kind === 'started' || state.kind === 'duplicate') {
    return (
      <div className={`tc-import-state ${state.kind === 'started' ? 'is-ok' : ''}`}>
        <Icon name={state.kind === 'started' ? 'checkCircle' : 'info'} size={15} />
        <span>{state.kind === 'started' ? 'Imported. The analysis has started.' : 'In Tender Desk.'}</span>
        <a className="action-link" href={href(['jobs', state.jobId])}>Open tender<Icon name="arrow" size={13} /></a>
      </div>
    )
  }
  if (state.kind === 'importing') {
    return <div className="tc-import-state"><span className="chat-dots" aria-hidden="true"><i /><i /><i /></span><span>{state.progress || 'Importing…'}</span></div>
  }
  return <div className="tc-import-state is-bad" role="alert"><Icon name="alert" size={15} /><span>{state.error}</span></div>
}

function ResultCard({ card, proposal = false, convId, imports, onImport, budgetLeft }) {
  const [notice, setNotice] = useState(null)
  const [open, setOpen] = useState(proposal && card.files?.length > 0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const state = imports[card.tdr] || (card.existing_job_id ? { kind: 'duplicate', jobId: card.existing_job_id } : null)
  const shownNotice = notice || (proposal && card.files ? { ...card, files: card.files } : null)
  const live = (card.status || 'live') !== 'closed'

  const preview = async () => {
    if (open) { setOpen(false); return }
    setOpen(true)
    if (notice) return
    setLoading(true)
    setError('')
    try {
      const n = await post(`${API}/conversations/${convId}/preview`, { tdr: card.tdr })
      setNotice(n)
      if (n.existing_job_id) onImport(card.tdr, { kind: 'duplicate', jobId: n.existing_job_id })
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  const place = [card.city, card.state].filter(Boolean).join(', ')
  const emd = money(notice?.emd)
  const value = money(card.value) || money(notice?.value)
  const busy = state?.kind === 'importing'
  const done = state?.kind === 'started' || state?.kind === 'duplicate'

  return (
    <article className={`tc-card ${proposal ? 'is-proposal' : ''}`} data-tdr={card.tdr}>
      {proposal && <div className="tc-proposal-label">Ready to import</div>}
      <div className="tc-top">
        <Chip tone={live ? 'ok' : 'muted'}>{live ? 'Live' : 'Closed'}</Chip>
        <span className="tc-tdr" title="TenderDetail reference (TDR)">TDR {card.tdr}</span>
        {card.deadline && (
          <span className="tc-deadline" title="Last date of bid submission">
            <Icon name="clock" size={13} />{card.deadline}{card.days_left && live ? <span className="tc-days"> · {card.days_left}</span> : null}
          </span>
        )}
      </div>
      <h4 className="tc-title" title={card.title}>{card.title || 'Untitled tender'}</h4>
      <div className="tc-meta">
        {card.authority && <span className="tc-authority">{card.authority}</span>}
        {place && <span>{place}</span>}
      </div>
      <div className="tc-figures">
        <span><span className="tc-fig-label">Value</span>{value || '—'}</span>
        <span><span className="tc-fig-label">EMD</span>{emd || (notice ? 'In the document' : '—')}</span>
      </div>
      {open && (loading ? <div className="tc-loading"><span className="chat-dots" aria-hidden="true"><i /><i /><i /></span>Opening the notice…</div>
        : error ? <p className="banner bad tc-error" role="alert">{error}</p>
          : shownNotice ? <NoticeDetails notice={shownNotice} /> : null)}
      <ImportState state={state} />
      <div className="tc-actions">
        <button type="button" className="btn small ghost" onClick={preview} aria-expanded={open}
          disabled={!open && !notice && budgetLeft <= 0} title={budgetLeft <= 0 && !notice ? 'TenderDetail budget used up for this search' : undefined}>
          <Icon name={open ? 'down' : 'chevron'} size={13} />{open ? 'Hide details' : 'Preview'}
        </button>
        {!done && (
          <button type="button" className={`btn small ${proposal ? 'primary' : ''}`} disabled={busy} onClick={() => onImport(card.tdr)}>
            {busy ? 'Importing…' : 'Import & analyse'}
          </button>
        )}
      </div>
    </article>
  )
}

function Message({ m, convId, imports, onImport, running, budgetLeft }) {
  const [more, setMore] = useState(false)
  if (m.role === 'user') return <div className="chat-msg is-user"><div className="chat-bubble">{m.text}</div></div>
  const proposalTdrs = new Set((m.proposals || []).map((p) => p.tdr))
  const cards = (m.cards || []).filter((c) => !proposalTdrs.has(c.tdr))
  return (
    <div className="chat-msg is-assistant">
      <Trail steps={m.steps} running={running} />
      {m.text && <div className={`chat-answer ${m.error ? 'is-error' : ''}`}><Reply text={m.text} /></div>}
      {(m.proposals || []).map((p) => (
        <ResultCard key={`p-${p.tdr}`} card={p} proposal convId={convId} imports={imports} onImport={onImport} budgetLeft={budgetLeft} />
      ))}
      {cards.length > 0 && (
        <div className="tc-grid">
          {cards.map((c) => <ResultCard key={c.tdr} card={c} convId={convId} imports={imports} onImport={onImport} budgetLeft={budgetLeft} />)}
        </div>
      )}
      {m.more?.length > 0 && (
        more
          ? <div className="tc-grid">{m.more.map((c) => <ResultCard key={c.tdr} card={c} convId={convId} imports={imports} onImport={onImport} budgetLeft={budgetLeft} />)}</div>
          : <button type="button" className="action-link chat-more" onClick={() => setMore(true)}>
              Show {m.more.length} more {m.more.length === 1 ? 'result' : 'results'}<Icon name="down" size={13} />
            </button>
      )}
    </div>
  )
}

export default function TenderChat({ onImported }) {
  const [conv, setConv] = useState(null)
  const [list, setList] = useState([])
  const [status, setStatus] = useState(null)
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const [imports, setImports] = useState({})
  const scroller = useRef(null)
  const input = useRef(null)
  const polls = useRef({})

  const refreshList = useCallback(() => call(`${API}/conversations`).then(setList).catch(() => {}), [])

  const open = useCallback(async (id) => {
    try {
      const c = await call(`${API}/conversations/${id}`)
      setConv(c)
      remember(c.id)
    } catch {
      remember(null)
      setConv(null)
    }
  }, [])

  useEffect(() => {
    call(`${API}/status`).then(setStatus).catch(() => setStatus(null))
    call(`${API}/conversations`).then((items) => {
      setList(items)
      // the conversation open last in this browser; on a new browser, the latest one (unless New search was pressed)
      const saved = remembered()
      const pick = saved === 'new' ? null : items.find((c) => c.id === saved) || items.find((c) => c.messages > 0) || null
      if (pick) open(pick.id)
    }).catch(() => {})
  }, [open])

  // While the assistant works, follow its progress.
  useEffect(() => {
    if (!conv?.running) return undefined
    const t = setInterval(async () => {
      try {
        const c = await call(`${API}/conversations/${conv.id}`)
        setConv(c)
        if (!c.running) { refreshList(); call(`${API}/status`).then(setStatus).catch(() => {}) }
      } catch { /* keep polling */ }
    }, 1200)
    return () => clearInterval(t)
  }, [conv?.running, conv?.id, refreshList])

  const convId = conv?.id
  const messageCount = conv?.messages?.length || 0
  const lastSteps = conv?.messages?.[messageCount - 1]?.steps?.length || 0
  useEffect(() => {
    const el = scroller.current
    if (el) el.scrollTop = el.scrollHeight
  }, [messageCount, lastSteps, conv?.running])

  useEffect(() => () => Object.values(polls.current).forEach(clearInterval), [])

  const setImport = useCallback((tdr, st) => setImports((prev) => ({ ...prev, [tdr]: st })), [])

  // Import states recorded on the server (they survive a reload); what this page did since wins.
  const serverImports = conv?.imports
  const known = { ...Object.fromEntries(Object.entries(serverImports || {}).map(([tdr, r]) => [tdr,
    r.state === 'started' ? { kind: 'duplicate', jobId: r.job_id }
      : r.state === 'downloading' ? { kind: 'importing', progress: r.progress }
        : { kind: 'failed', error: r.error || 'The import failed.' }])), ...imports }

  const follow = useCallback((tdr) => {
    clearInterval(polls.current[tdr])
    polls.current[tdr] = setInterval(async () => {
      try {
        const r = await call(`${API}/imports/${tdr}`)
        if (r.state === 'started') {
          clearInterval(polls.current[tdr])
          setImport(tdr, { kind: 'started', jobId: r.job_id })
          onImported?.()
          call(`${API}/status`).then(setStatus).catch(() => {})
        } else if (r.state === 'failed') {
          clearInterval(polls.current[tdr])
          setImport(tdr, { kind: 'failed', error: r.error || 'The import failed.' })
        } else {
          setImport(tdr, { kind: 'importing', progress: r.progress })
        }
      } catch { /* keep polling */ }
    }, 1500)
  }, [onImported, setImport])

  useEffect(() => {
    Object.entries(serverImports || {}).forEach(([tdr, r]) => {
      if (r.state === 'downloading' && !polls.current[tdr]) follow(tdr)
    })
  }, [serverImports, follow])

  const doImport = useCallback(async (tdr, given) => {
    if (given) { setImport(tdr, given); return }
    setImport(tdr, { kind: 'importing', progress: 'Reading the notice' })
    try {
      await post(`${API}/conversations/${convId}/import`, { tdr })
      follow(tdr)
    } catch (err) {
      if (err.body?.code === 'DUPLICATE' && err.body.job_id) setImport(tdr, { kind: 'duplicate', jobId: err.body.job_id })
      else if (err.body?.code === 'IN_PROGRESS') follow(tdr)
      else setImport(tdr, { kind: 'failed', error: err.message })
    }
  }, [convId, follow, setImport])

  const send = async (e) => {
    e?.preventDefault()
    const message = text.trim()
    if (!message || sending || conv?.running) return
    setSending(true)
    setError('')
    try {
      let id = conv?.id
      if (!id) {
        const created = await post(`${API}/conversations`)
        id = created.id
        remember(id)
      }
      const c = await post(`${API}/conversations/${id}/messages`, { text: message })
      setConv(c)
      setText('')
      refreshList()
    } catch (err) {
      setError(err.message)
    } finally {
      setSending(false)
      input.current?.focus()
    }
  }

  const fresh = () => {
    setConv(null)
    remember('new')
    setText('')
    setError('')
    input.current?.focus()
  }

  const messages = conv?.messages || []
  const lastAssistant = [...messages].reverse().find((m) => m.role === 'assistant')
  const waitingForFirst = conv?.running && messages.at(-1)?.role === 'user'
  const budget = status?.td_budget_per_conversation ?? 20
  const budgetLeft = budget - (conv?.budget?.td_calls || 0)
  const others = list.filter((c) => c.id !== conv?.id && c.messages > 0).slice(0, 12)

  return (
    <section className="card chat-card" aria-label="Find a tender">
      <header className="chat-head">
        <div>
          <h3>Find a tender</h3>
          <span className="card-sub">Searches TenderDetail. Nothing is imported until you press Import &amp; analyse.</span>
        </div>
        <div className="chat-head-actions">
          {others.length > 0 && (
            <label className="chat-history">
              <span className="visually-hidden">Earlier searches</span>
              <select value="" onChange={(e) => e.target.value && open(e.target.value)} aria-label="Earlier searches">
                <option value="">Earlier searches</option>
                {others.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
              </select>
            </label>
          )}
          {conv && <button type="button" className="btn small" onClick={fresh}><Icon name="plus" size={13} />New search</button>}
        </div>
      </header>

      <div className={`chat-scroll ${messages.length === 0 && !conv?.running ? 'is-empty' : ''}`} ref={scroller} aria-live="polite">
        {messages.length === 0 ? (
          <div className="chat-empty">
            <p className="chat-empty-lead">Say what kind of tender you're after: the work, the state, live or closed. The assistant picks search words, tries a few, and asks when something is unclear.</p>
            <div className="chat-examples">
              {EXAMPLES.map((ex) => (
                <button key={ex} type="button" className="pill-toggle" onClick={() => { setText(ex); input.current?.focus() }}>{ex}</button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((m) => (
            <Message key={m.id} m={m} convId={conv.id} imports={known} onImport={doImport} budgetLeft={budgetLeft}
              running={conv.running && m === lastAssistant && m === messages.at(-1)} />
          ))
        )}
        {waitingForFirst && <div className="chat-msg is-assistant"><Trail steps={[]} running /></div>}
      </div>

      <form className="chat-composer" onSubmit={send}>
        <textarea
          ref={input}
          rows={2}
          value={text}
          maxLength={1500}
          placeholder={messages.length ? 'Reply, narrow it down, or ask for details of a tender…' : 'e.g. website development tenders in Maharashtra, live only'}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }}
          aria-label="Message to the tender search assistant"
          disabled={sending}
        />
        <button className="btn primary" type="submit" disabled={sending || conv?.running || !text.trim()}>
          {conv?.running ? 'Searching…' : 'Send'}
        </button>
      </form>
      <div className="chat-foot">
        {error ? <span className="chat-foot-error" role="alert">{error}</span> : (
          <>
            <span>Enter to send, Shift+Enter for a new line.</span>
            {status && (
              <span className="chat-foot-meta num">
                {conv ? `${Math.max(0, budgetLeft)} of ${budget} TenderDetail lookups left in this search` : `Up to ${budget} TenderDetail lookups per search`}
                {' · '}{status.imports_today} of {status.daily_cap} imports today
              </span>
            )}
          </>
        )}
      </div>
    </section>
  )
}
