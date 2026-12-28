// Web edition of the quiz server. Answer keys and the deadline stay on the server.
const crypto = require("crypto");
const LIMIT = 3, NEGATIVE = 0;
const URL_ = process.env.UPSTASH_REDIS_REST_URL || process.env.KV_REST_API_URL;
const TOKEN = process.env.UPSTASH_REDIS_REST_TOKEN || process.env.KV_REST_API_TOKEN;
const memory = new Map(); // local testing only

async function redis(...cmd) {
  if (URL_) {
    const r = await fetch(URL_, { method: "POST", headers: { Authorization: `Bearer ${TOKEN}` }, body: JSON.stringify(cmd) });
    const j = await r.json();
    if (j.error) throw new Error(j.error);
    return j.result;
  }
  if (process.env.VERCEL) throw new Error("Connect an Upstash Redis database in Vercel first");
  const [op, key, field, value] = cmd;
  if (op === "GET") return memory.get(key) ?? null;
  if (op === "SET") return memory.set(key, field) && "OK";
  const h = memory.get(key) || memory.set(key, new Map()).get(key);
  if (op === "HGET") return h.get(field) ?? null;
  if (op === "HSET") return h.set(field, value) && 1;
  if (op === "HSETNX") return h.has(field) ? 0 : (h.set(field, value), 1);
  if (op === "HGETALL") return [...h].flat();
}

const need = (ok, message) => { if (!ok) throw Object.assign(new Error(message), { status: 400 }); };
const shuffle = a => { for (let i = a.length - 1; i > 0; i--) { const j = crypto.randomInt(i + 1); [a[i], a[j]] = [a[j], a[i]]; } return a; };
const deadline = (s, exam) => s.start + (exam.duration + exam.extra + (s.extra || 0)) * 1000;
function score(s) {
  let right = 0, wrong = 0;
  s.keys.forEach((k, i) => { if (s.answers[i] === k) right++; else if (s.answers[i] != null) wrong++; });
  return Math.max(0, right - wrong * NEGATIVE);
}
function view(s, exam) {
  const status = s.status !== "In progress" ? s.status : Date.now() > deadline(s, exam) ? "Timed out" : "In progress";
  const done = status !== "In progress";
  return { name: s.name, roll: s.roll, ip: s.ip, status, done, violations: s.violations,
    rejoinRequested: Boolean(s.rejoinRequested),
    answered: Object.keys(s.answers).length, total: s.keys.length, correct: done ? score(s) : null,
    remaining: done ? 0 : Math.max(0, Math.round((deadline(s, exam) - Date.now()) / 1000)),
    ...(done && s.questions ? {
      review: s.questions.map((q, i) => ({
        question: q.question,
        options: q.options,
        selected: s.answers[i] ?? null,
        correct: s.keys[i],
      })),
    } : {}) };
}

async function act(b, ip) {
  const exam = JSON.parse((await redis("GET", "exam")) || "null");
  const teacher = () => {
    need(process.env.TEACHER_KEY, "TEACHER_KEY is not set in Vercel Environment Variables (add it and Redeploy)");
    need(String(b.key || "").trim() === process.env.TEACHER_KEY.trim(), "Wrong teacher key");
  };

  if (b.action === "setup") {
    teacher();
    need(Array.isArray(b.questions) && b.questions.length > 0 && b.questions.length <= 200, "Upload 1 to 200 questions");
    const questions = b.questions.map((q, n) => {
      const text = String(q.question || "").trim(), options = (q.options || []).map(o => String(o).trim());
      const answer = "ABCD".indexOf(String(q.answer || "").trim().toUpperCase());
      need(text && options.length === 4 && options.every(Boolean) && new Set(options).size === 4 && answer >= 0 && String(q.answer).trim().length === 1, `Row ${n + 2} is invalid`);
      return { text, options, answer };
    });
    const minutes = Number(b.minutes);
    need(minutes >= 1 && minutes <= 180, "Duration must be 1 to 180 minutes");
    await redis("SET", "exam", JSON.stringify({ id: crypto.randomUUID(), questions, duration: minutes * 60, extra: 0 }));
    return { count: questions.length };
  }
  need(exam, "The teacher has not opened an exam yet");
  const table = `sessions:${exam.id}`;

  if (b.action === "list") {
    teacher();
    const flat = (await redis("HGETALL", table)) || [];
    return { rows: flat.filter((_, i) => i % 2).map(v => view(JSON.parse(v), exam)) };
  }
  if (b.action === "extend") {
    teacher();
    if (b.mode === "set") {
      const minutes = Number(b.minutes);
      need(minutes >= 1 && minutes <= 180, "Duration must be 1 to 180 minutes");
      exam.duration = minutes * 60;
      exam.extra = 0;
    } else {
      const delta = Number.isFinite(Number(b.seconds)) ? Number(b.seconds) : 60;
      need(delta !== 0, "Adjustment must be non-zero");
      const nextTotal = Math.max(60, exam.duration + exam.extra + delta);
      exam.extra = nextTotal - exam.duration;
    }
    await redis("SET", "exam", JSON.stringify(exam));
    return { durationMinutes: Math.round((exam.duration + exam.extra) / 60) };
  }
  if (b.action === "rejoin_decide") {
    teacher();
    const rollId = String(b.roll || "").trim().toLowerCase();
    need(rollId, "Roll number required");
    const s = JSON.parse((await redis("HGET", table, rollId)) || "null");
    need(s, "Session not found");
    s.rejoinRequested = false;
    s.rejoinApproved = Boolean(b.accept);
    s.rejoinRejected = !b.accept;
    await redis("HSET", table, rollId, JSON.stringify(s));
    return { ok: true };
  }
  const name = String(b.name || "").trim().slice(0, 100), roll = String(b.roll || "").trim().slice(0, 60);
  need(roll, "Enter your roll number");
  const id = roll.toLowerCase();

  if (b.action === "register") {
    need(name, "Enter your name");
    const keys = [], questions = shuffle([...exam.questions]).map(q => {
      const order = shuffle([0, 1, 2, 3]);
      keys.push(order.indexOf(q.answer));
      return { question: q.text, options: order.map(i => q.options[i]) };
    });
    const s = { name, roll, ip, token: crypto.randomUUID(), start: Date.now(), status: "In progress", violations: 0, answers: {}, keys, questions };
    if (!(await redis("HSETNX", table, id, JSON.stringify(s)))) {
      const existing = JSON.parse((await redis("HGET", table, id)) || "null");
      const st = existing ? view(existing, exam).status : "Submitted";
      throw Object.assign(new Error("This roll number already has a session"), { status: 400, rejoinEligible: st !== "Submitted" });
    }
    return { token: s.token, questions, limit: LIMIT, ...view(s, exam) };
  }
  if (b.action === "rejoin_request") {
    need(name, "Enter your name");
    const s = JSON.parse((await redis("HGET", table, id)) || "null");
    need(s, "No previous session found for this roll number");
    need(view(s, exam).status !== "Submitted", "This roll number has already submitted the quiz");
    s.rejoinRequested = true;
    s.rejoinApproved = false;
    s.rejoinRejected = false;
    await redis("HSET", table, id, JSON.stringify(s));
    return { pending: true };
  }
  if (b.action === "rejoin_poll") {
    const s = JSON.parse((await redis("HGET", table, id)) || "null");
    need(s, "Session not found");
    if (s.rejoinRejected) {
      s.rejoinRejected = false;
      s.rejoinRequested = false;
      await redis("HSET", table, id, JSON.stringify(s));
      return { rejected: true, error: "Teacher declined the rejoin request" };
    }
    if (s.rejoinApproved) {
      s.rejoinApproved = false;
      s.rejoinRequested = false;
      s.token = crypto.randomUUID();
      s.status = "In progress";
      if (s.violations >= LIMIT) s.violations = 0;
      const left = deadline(s, exam) - Date.now();
      if (left <= 0) s.extra = (s.extra || 0) + Math.ceil(-left / 1000) + 60;
      await redis("HSET", table, id, JSON.stringify(s));
      return { approved: true, token: s.token, questions: s.questions, answers: s.answers, limit: LIMIT, ...view(s, exam) };
    }
    return { pending: true };
  }
  need(b.action === "sync", "Unknown action");
  const s = JSON.parse((await redis("HGET", table, id)) || "null");
  need(s && s.token === b.token, "Session not found");
  if (!view(s, exam).done) {
    for (const [q, c] of Object.entries(b.answers || {}))
      if (s.keys[q] !== undefined && [0, 1, 2, 3].includes(c)) s.answers[q] = c;
    if (b.violation && ++s.violations >= LIMIT) s.status = "Auto-Submit";
    else if (b.submit) s.status = "Submitted";
  } else if (s.status === "In progress") s.status = "Timed out";
  await redis("HSET", table, id, JSON.stringify(s));
  return view(s, exam);
}

module.exports = async (req, res) => {
  try {
    need(req.method === "POST", "Use POST");
    res.status(200).json(await act(req.body || {}, String(req.headers["x-forwarded-for"] || "").split(",")[0]));
  } catch (e) {
    res.status(e.status || 500).json({ error: e.message, ...(e.rejoinEligible ? { rejoinEligible: true } : {}) });
  }
};
