/* ══════════════════════════════════════════════════════════════════════════
   落子 Luozi v2 — desktop mini window UI logic (vanilla JS, no dependencies)

   Modes
   ─────
   real : `window.pywebview.api` is available (started by luozi_v2/app.py).
   mock : no pywebview bridge (opened directly via file://) — a local, in-memory
          Mock reproduces the exact API contract and runs a scripted demo.
          Add `?mock=1` to force mock even inside pywebview, `?real=1` to force
          real, `?auto=0` to disable the auto demo, `?speed=2` to speed it up.

   API contract (provided by luozi_v2/app.py::AppApi)
   ───────────────────────────────────────────────────
   bootstrap() -> {ok, version, app_name, settings{model,base_url,keep_apps_open,
                   max_steps}, has_api_key, allowed_models, status, history, paths}
   poll_events(after:int) -> {ok, events:[{id, ts, type, ...}], next, status}
   run_task(task:str) -> {ok, queued, position, message}
   clear_history() -> {ok}
   get_status() -> {ok, status}
   save_settings({model, base_url, keep_apps_open, max_steps, api_key?, clear_api_key?})
                 -> {ok, settings, has_api_key} | {ok:false, error, ...}
   test_api() -> {ok, message, latency_ms}
   voice_start() -> {ok, already_running, message}
   minimize() / hide_window() / show_window() / open_data_dir() / quit_app()
                 -> {ok, ...}
   Events: user(task), queued(task, position), start(task), step(task, turn, tool,
           summary, ok, verified, elapsed_s), answer(task, success, answer, steps,
           elapsed_s, error, need_user, trace, model, ts), cleanup(summary), error(message)
   ══════════════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  /* ── Constants ────────────────────────────────────────────────────────── */
  const MAX_COMPLETED = 5;
  const POLL_MS = 300;
  const OFFLINE_POLL_MS = 1200;
  const MAX_INPUT = 2000;
  const LS_DRAFT = 'luozi.v2.ui.draft';
  const LS_CLEAR = 'luozi.v2.ui.clear';
  const DEFAULT_SETTINGS = { model: 'qwen3.8-flash', base_url: '', keep_apps_open: true, max_steps: 8 };
  const DEFAULT_VOICE_MODEL = 'qwen3.8-omni-flash-realtime';
  const DEFAULT_VOICE_LANGUAGE = '中文（自动识别）';
  const COMPACT_BREAKPOINT_HEIGHT = 430;
  const COMPACT_BREAKPOINT_WIDTH = 520;
  const VOICE_KEEP_FINALS = 8;
  const VOICE_KEEP_TASKS = 4;

  const MODEL_META = {
    'qwen3.8-flash': {
      option: 'qwen3.8-flash · 推荐 / 更快',
      badge: '推荐 · 更快',
      hint: 'Flash 响应更快，适合日常桌面任务；复杂多步任务可选 Max。'
    },
    'qwen3.8-max': {
      option: 'qwen3.8-max · 更强推理',
      badge: '更强推理',
      hint: 'Max 推理更稳，适合多步、易出错的复杂任务；响应会比 Flash 略慢。'
    },
    'qwen4-max': {
      option: 'qwen4-max · 旗舰',
      badge: '旗舰',
      hint: 'qwen4-max 能力最强，适合复杂规划；耗时与费用也相对更高。'
    }
  };

  const TOOL_META = {
    open_app: { label: '打开应用', icon: 'window' },
    close_app: { label: '关闭应用', icon: 'window' },
    get_state: { label: '查看状态', icon: 'list' },
    list_windows: { label: '查看窗口', icon: 'list' },
    calculator_compute: { label: '计算器', icon: 'calculator' },
    explorer_list: { label: '浏览目录', icon: 'folder' },
    list_files: { label: '列出文件', icon: 'folder' },
    read_text: { label: '读取文本', icon: 'terminal' },
    write_text: { label: '写入文本', icon: 'terminal' },
    append_text: { label: '追加文本', icon: 'terminal' },
    rename_path: { label: '重命名', icon: 'terminal' },
    delete_path: { label: '删除文件', icon: 'trash' },
    browser_open: { label: '打开浏览器', icon: 'globe' },
    browser_read: { label: '读取网页', icon: 'globe' },
    browser_fill: { label: '填写网页', icon: 'keyboard' },
    browser_select: { label: '选择选项', icon: 'globe' },
    browser_click: { label: '点击网页', icon: 'pointer' },
    browser_close: { label: '关闭浏览器', icon: 'globe' },
    browser_new_window: { label: '新建窗口', icon: 'window' },
    browser_maximize: { label: '最大化窗口', icon: 'window' },
    browser_pages: { label: '查看页面', icon: 'globe' },
    visual_click: { label: '视觉点击', icon: 'pointer' },
    wechat_enter: { label: '进入微信', icon: 'chat' },
    wechat_open_chat: { label: '打开聊天', icon: 'chat' },
    desktop_click: { label: '桌面点击', icon: 'pointer' },
    read_window: { label: '读取窗口', icon: 'window' },
    press_keys: { label: '按键', icon: 'keyboard' },
    type_text: { label: '输入文字', icon: 'keyboard' },
    uia_find: { label: '查找控件', icon: 'search' },
    uia_click: { label: '点击控件', icon: 'pointer' },
    uia_set_text: { label: '填写控件', icon: 'keyboard' },
    ask_user: { label: '询问你', icon: 'help' },
    finish: { label: '收尾检查', icon: 'sparkles' },
    planner_error: { label: '规划', icon: 'alert-triangle' },
    llm_error: { label: '模型调用', icon: 'alert-triangle' },
    fake_tool: { label: '模拟工具', icon: 'terminal' }
  };

  const qs = new URLSearchParams(location.search);
  const FORCE_MOCK = qs.get('mock') === '1';
  const FORCE_REAL = qs.get('real') === '1';
  const AUTO_DEMO = qs.get('auto') !== '0';
  const QUERY_SPEED = (function () {
    const n = parseFloat(qs.get('speed') || '1');
    return Number.isFinite(n) ? Math.min(8, Math.max(0.25, n)) : 1;
  })();

  /* ── Tiny helpers ─────────────────────────────────────────────────────── */
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const el = (id) => document.getElementById(id);
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const now = () => Date.now();
  const pad2 = (n) => String(n).padStart(2, '0');
  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (value) => String(value == null ? '' : value).replace(/[&<>"']/g, (c) => ESC_MAP[c]);
  const icon = (name, extra) => '<svg class="ico' + (extra ? ' ' + extra : '') + '" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  const clampInt = (value, min, max, fallback) => {
    const n = Number(value);
    if (!Number.isFinite(n)) return fallback;
    return Math.min(max, Math.max(min, Math.round(n)));
  };
  const truncate = (text, n) => {
    const s = String(text == null ? '' : text);
    return s.length > n ? s.slice(0, Math.max(1, n - 1)) + '…' : s;
  };
  const prefersReduced = () => {
    try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) { return false; }
  };
  function errText(err) {
    if (err == null) return '未知错误';
    let msg;
    if (typeof err === 'string') msg = err;
    else if (err.message) msg = String(err.message);
    else if (err.error) msg = String(err.error);
    else { try { msg = JSON.stringify(err); } catch (e) { msg = String(err); } }
    msg = msg.replace(/^Error:\s*/i, '').replace(/\s+/g, ' ').trim();
    return truncate(msg || '未知错误', 280);
  }
  function withTimeout(promise, ms, message) {
    let timer = null;
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(message || '操作超时，请稍后重试')), ms);
    });
    return Promise.race([Promise.resolve(promise), timeout]).finally(() => clearTimeout(timer));
  }
  function safeStoreGet(key) {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }
  function safeStoreSet(key, value) {
    try {
      if (value == null || value === '') window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, value);
    } catch (e) { /* file:// localStorage can be unavailable — non fatal */ }
  }
  function fmtDur(seconds) {
    const v = Number(seconds);
    if (!Number.isFinite(v)) return '';
    return (v < 10 ? v.toFixed(1) : v.toFixed(0)) + 's';
  }
  function fmtClock(ms) {
    const s = Math.max(0, Math.floor(Number(ms || 0) / 1000));
    return pad2(Math.floor(s / 60)) + ':' + pad2(s % 60);
  }
  function loadClear() {
    try {
      const raw = safeStoreGet(LS_CLEAR);
      if (!raw) return null;
      const obj = JSON.parse(raw);
      if (obj && Number.isFinite(Number(obj.mark)) && Number.isFinite(Number(obj.ts))) {
        return { mark: Number(obj.mark), ts: Number(obj.ts) };
      }
    } catch (e) { /* ignore */ }
    return null;
  }
  function saveClear(value) {
    try { safeStoreSet(LS_CLEAR, value ? JSON.stringify(value) : ''); } catch (e) { /* ignore */ }
  }
  function loadDraft() {
    const raw = safeStoreGet(LS_DRAFT);
    return typeof raw === 'string' ? raw.slice(0, MAX_INPUT) : '';
  }

  /* ── State ────────────────────────────────────────────────────────────── */
  const S = {
    mode: 'pending',          // pending | mock | real
    booted: false,
    bootError: '',
    bootAttempt: 0,
    forceMockNow: false,
    view: 'home',
    cursor: 0,
    clear: loadClear(),
    tasks: [],
    queue: [],
    serverRunning: false,
    currentTask: null,
    offline: false,
    pollFailures: 0,
    pollTimer: null,
    polling: false,
    pollStartedAt: 0,
    lastSubmitAt: 0,
    settings: Object.assign({}, DEFAULT_SETTINGS),
    hasKey: false,
    allowedModels: ['qwen3.8-flash', 'qwen3.8-max', 'qwen4-max'],
    version: '0.2.1',
    appName: '落子 Luozi v2',
    paths: { data: '', logs: '', traces: '', sandbox: '' },
    frozen: false,
    voiceModel: DEFAULT_VOICE_MODEL,
    bootHistory: [],
    bootStatus: null,
    bootHintTimer: null,
    // transient UI flags
    submitting: false,
    voicePending: false,
    testPending: false,
    saving: false,
    clearing: false,
    winPending: false,
    testResult: null,
    coverKind: null,
    quitArmed: false,
    quitTimer: null,
    cardSeq: 0,
    voiceSeq: 0,
    newCardId: null,
    newStepKey: null,
    copyCardId: null,
    copyTimer: null,
    answerOpen: {},
    answerOverflow: {},
    follow: false,
    smoothScroll: false,
    userTouched: false,
    autoDemoStarted: false,
    demoSkipped: false,
    lastStartAt: 0,
    voiceNoticeTimer: null,
    lastAnswerInfo: null,
    // v2.1 — compact voice mini window + voice input records
    compact: false,
    compactPending: false,
    compactAuto: false,
    bootCompact: false,
    compactForceScroll: false,
    copyVoiceId: null,
    copyVoiceTimer: null,
    resizeTimer: null,
    voice: makeVoiceState()
  };

  // Voice panel state: transcript / status / records from voice_* events (and the Mock).
  // In-memory only — the backend event replay rebuilds it after a reload.
  function makeVoiceState() {
    return {
      running: false,
      state: 'idle',                 // connecting | listening | executing | idle | error | exited
      language: DEFAULT_VOICE_LANGUAGE,
      message: '',
      partial: '',                   // live partial transcript (rolling)
      speechActive: false,
      lastFinal: '',                 // latest final utterance (shown when no partial)
      lastFinalExecuting: false,
      lastFinalQueued: false,
      lastFinalIgnored: false,
      finals: [],                    // last N finals [{text, ts, executing, queued, position, ignored}]
      queued: [],                    // pending voice tasks [{task, position}]
      tasks: [],                     // voice task cards [{id, task, state, steps[], answer, error, ...}]
      current: null,
      lastAnswer: null,
      exitCode: null,
      boot: null
    };
  }

  // Settings form draft (in memory only — the API key is never persisted by the UI).
  const F = {
    model: DEFAULT_SETTINGS.model,
    base_url: '',
    keep_apps_open: true,
    max_steps: 8,
    apiKey: '',
    clearKey: false,
    showKey: false
  };

  let els = {};

  /* ── Mock backend (mirrors luozi_v2/app.py::AppApi) ───────────────────── */
  const Mock = (function () {
    const ALLOWED = ['qwen3.8-flash', 'qwen3.8-max', 'qwen4-max'];
    const MOCK_PATHS = {
      data: 'C:\\Users\\Administrator\\AppData\\Roaming\\LuoziV2',
      logs: 'C:\\Users\\Administrator\\AppData\\Local\\LuoziV2\\logs',
      traces: 'C:\\Users\\Administrator\\AppData\\Local\\LuoziV2\\traces',
      sandbox: 'C:\\Users\\Administrator\\AppData\\Local\\LuoziV2\\sandbox'
    };
    const st = {
      settings: Object.assign({}, DEFAULT_SETTINGS),
      hasKey: true,
      history: [],
      events: [],
      nextId: 1,
      queue: [],
      current: null,
      timers: new Set(),
      speed: QUERY_SPEED,
      forceScenario: null,
      testFailNext: false,
      voiceFailNext: false,
      voiceRunning: false,
      voiceState: 'idle',
      voiceLanguage: '中文（自动识别）',
      voiceScenario: 'normal',      // normal | long | fail | ask  (debug scenarios)
      compact: false,
      tickScheduled: false
    };

    function nowSec() { return Date.now() / 1000; }
    function emit(type, fields) {
      const ev = Object.assign({ id: st.nextId++, ts: nowSec(), type: type }, fields || {});
      st.events.push(ev);
      if (st.events.length > 900) st.events.splice(0, st.events.length - 900);
      return ev;
    }
    function later(fn, ms) {
      const wait = Math.max(6, Math.round(ms / st.speed));
      const id = setTimeout(function () {
        st.timers.delete(id);
        try { fn(); } catch (e) { /* mock must never crash the UI */ }
      }, wait);
      st.timers.add(id);
      return id;
    }
    function clearTimers() {
      st.timers.forEach((id) => clearTimeout(id));
      st.timers.clear();
      st.tickScheduled = false;
    }
    function status() {
      return {
        running: st.current !== null,
        current_task: st.current,
        queue_len: st.queue.length,
        queue: st.queue.slice(),
        history_len: st.history.length
      };
    }
    function scheduleTick(delay) {
      if (st.tickScheduled) return;
      st.tickScheduled = true;
      later(function () { st.tickScheduled = false; workerTick(); }, delay == null ? 90 : delay);
    }
    function workerTick() {
      if (st.current !== null) return;
      if (!st.queue.length) return;
      const task = st.queue.shift();
      st.current = task;
      emit('start', { task: task });
      runScript(task);
    }
    function finishTask(task, script, elapsed) {
      st.current = null;
      const entry = {
        task: task,
        success: !!script.success,
        answer: script.answer || '',
        steps: script.steps.length,
        elapsed_s: Number(Number(elapsed).toFixed(2)),
        error: script.error || null,
        need_user: !!script.need_user,
        trace: script.trace || null,
        model: st.settings.model,
        ts: nowSec()
      };
      st.history.push(entry);
      if (st.history.length > 20) st.history.shift();
      emit('answer', Object.assign({}, entry));
      if (!st.settings.keep_apps_open && entry.success) {
        emit('cleanup', { summary: '已关闭本任务打开的应用（演示）' });
      }
      if (st.queue.length) scheduleTick(260);
    }
    function runScript(task) {
      let script = st.forceScenario ? buildScript(st.forceScenario, task) : pickScript(task);
      st.forceScenario = null;
      let i = 0;
      const next = function () {
        if (i < script.steps.length) {
          const s = script.steps[i++];
          later(function () {
            emit('step', {
              task: task, turn: i, tool: s.tool, summary: s.summary,
              ok: s.ok !== false, verified: !!s.verified, elapsed_s: s.elapsed_s == null ? null : s.elapsed_s
            });
            next();
          }, s.delay || 800);
        } else {
          const total = script.steps.reduce((sum, s) => sum + (Number(s.elapsed_s) || 0), 0);
          later(function () { finishTask(task, script, total); }, script.answerDelay || 480);
        }
      };
      next();
    }

    function buildScript(kind, task) {
      if (kind === 'fail') return failScript();
      if (kind === 'ask') return askScript();
      if (kind === 'long') return longScript();
      if (kind === 'chat') return chatScript();
      if (kind === 'quark') return quarkScript();
      if (kind === 'search') return searchScript();
      if (kind === 'closecalc') return closeCalcScript();
      if (kind === 'calc') return calcScript();
      return genericScript(task);
    }
    function pickScript(task) {
      const t = String(task || '');
      if (/算一下/.test(t) && !/\d/.test(t)) return askScript();
      if (/长文|长答案|写一段|写一篇|详细说明|详细介绍|总结一下/.test(t)) return longScript();
      if (/失败测试|演示失败|不存在|打不开|找不到应用/.test(t)) return failScript();
      if (/关闭|关掉|退出/.test(t) && /计算器/.test(t)) return closeCalcScript();
      if (/计算|计算器|算一算/.test(t) && /\d/.test(t)) return calcScript();
      if (/电赛|聊天框|微信/.test(t)) return chatScript();
      if (/夸克/.test(t)) return quarkScript();
      if (/搜索|冒险王|百度|必应|google/i.test(t)) return searchScript();
      return genericScript(t);
    }

    function calcScript() {
      return {
        success: true,
        steps: [
          { tool: 'open_app', summary: '打开应用「计算器」，窗口已出现', ok: true, verified: true, elapsed_s: 1.04, delay: 840 },
          { tool: 'press_keys', summary: '在计算器中依次输入 12 + 34', ok: true, verified: true, elapsed_s: 0.78, delay: 930 },
          { tool: 'calculator_compute', summary: '计算 12 + 34，读取显示结果 46', ok: true, verified: true, elapsed_s: 0.36, delay: 780 },
          { tool: 'get_state', summary: '确认计算器显示 46，前台窗口正确', ok: true, verified: true, elapsed_s: 0.42, delay: 720 }
        ],
        answer: '已打开「计算器」并完成计算：\n\n**12 + 34 = 46**\n\n计算器窗口保持打开，方便你继续使用。'
      };
    }
    function closeCalcScript() {
      return {
        success: true,
        steps: [
          { tool: 'close_app', summary: '关闭「计算器」窗口', ok: true, verified: true, elapsed_s: 0.62, delay: 700 },
          { tool: 'list_windows', summary: '确认计算器窗口已从桌面消失', ok: true, verified: true, elapsed_s: 0.31, delay: 620 }
        ],
        answer: '已关闭计算器窗口，桌面恢复原样。'
      };
    }
    function chatScript() {
      return {
        success: true,
        steps: [
          { tool: 'open_app', summary: '打开微信，确认主窗口出现', ok: true, verified: true, elapsed_s: 1.32, delay: 960 },
          { tool: 'wechat_open_chat', summary: '在会话列表中找到并打开「电赛小组」', ok: true, verified: true, elapsed_s: 1.18, delay: 1080 },
          { tool: 'read_window', summary: '读取当前窗口标题，确认已进入「电赛小组」', ok: true, verified: true, elapsed_s: 0.44, delay: 760 }
        ],
        answer: '已打开微信，并进入「电赛小组」的聊天框。\n\n微信窗口保持打开，你可以直接继续聊天。'
      };
    }
    function quarkScript() {
      return {
        success: true,
        steps: [
          { tool: 'open_app', summary: '打开夸克浏览器', ok: true, verified: true, elapsed_s: 1.26, delay: 980 },
          { tool: 'list_windows', summary: '确认夸克窗口已出现在前台', ok: true, verified: true, elapsed_s: 0.31, delay: 680 }
        ],
        answer: '已打开夸克浏览器，窗口保持在前台。\n\n需要我继续在里面搜索什么吗？'
      };
    }
    function searchScript() {
      return {
        success: true,
        steps: [
          { tool: 'browser_open', summary: '在浏览器中搜索「冒险王」', ok: true, verified: true, elapsed_s: 1.72, delay: 1040 },
          { tool: 'browser_read', summary: '读取搜索结果页，确认结果与「冒险王」相关', ok: true, verified: true, elapsed_s: 0.86, delay: 900 },
          { tool: 'get_state', summary: '确认浏览器窗口处于前台并保持打开', ok: true, verified: true, elapsed_s: 0.35, delay: 650 }
        ],
        answer: '已在浏览器中搜索「冒险王」，搜索结果页已打开。\n\n页面保持打开，你可以直接查看结果。'
      };
    }
    function genericScript(task) {
      return {
        success: true,
        steps: [
          { tool: 'list_windows', summary: '查看当前桌面窗口，确认从哪里开始', ok: true, verified: true, elapsed_s: 0.34, delay: 680 },
          { tool: 'get_state', summary: '确认当前前台窗口与任务上下文', ok: true, verified: true, elapsed_s: 0.28, delay: 640 }
        ],
        answer: '演示完成：已模拟执行「' + task + '」。\n\n当前是 Mock 预览，不会真的操作电脑；在真实应用中，这里会由落子逐步操作并带回真实结果。'
      };
    }
    function failScript() {
      return {
        success: false,
        error: 'open_app 失败：未找到匹配的应用',
        answer: '很抱歉，没有找到这个应用，所以没能完成任务。\n\n可以确认一下应用名称，或者告诉我它大概安装在哪里，我再试一次。',
        steps: [
          { tool: 'open_app', summary: '尝试打开目标应用，未找到匹配的程序', ok: false, verified: false, elapsed_s: 0.92, delay: 820 },
          { tool: 'list_windows', summary: '检查桌面窗口，确认目标应用没有出现', ok: true, verified: true, elapsed_s: 0.38, delay: 640 }
        ]
      };
    }
    function askScript() {
      return {
        success: false,
        need_user: true,
        answer: '你想计算什么算式呢？告诉我具体的数字，例如「12 + 34」，我就打开计算器帮你算。',
        steps: [
          { tool: 'ask_user', summary: '你想计算什么算式呢？告诉我具体的数字，例如「12 + 34」。', ok: true, verified: false, elapsed_s: null, delay: 700 }
        ]
      };
    }
    function longScript() {
      return {
        success: true,
        steps: [
          { tool: 'get_state', summary: '查看当前桌面与正在使用的应用', ok: true, verified: true, elapsed_s: 0.36, delay: 680 },
          { tool: 'write_text', summary: '整理说明内容并写入结果', ok: true, verified: true, elapsed_s: 0.54, delay: 720 }
        ],
        answer: [
          '已整理一份关于「桌面任务自动化」的简短说明，供你参考：',
          '',
          '## 一句话理解',
          '',
          '落子把「听懂一句话」和「动手操作电脑」拆成两步：**先规划，再执行**。每一步工具调用都会留下结果，方便核对。',
          '',
          '## 它能做什么',
          '',
          '- 打开应用并完成界面内的点击、输入与滚动',
          '- 在浏览器里搜索、读取页面与切换窗口',
          '- 把多步任务拆开执行，遇到问题会停下来说明原因',
          '',
          '## 什么时候适合交给它',
          '',
          '1. 目标清晰、结果好验证的小任务，例如打开计算器算出结果',
          '2. 需要跨两三个应用切换的重复操作',
          '3. 你希望「说一句就去做」，但又想看见每一步在做什么的场景',
          '',
          '## 一点提醒',
          '',
          '- 复杂任务建议把 **最大工具步数** 调到 10–12',
          '- 涉及账号、支付或删除操作时，请在旁边确认后再继续',
          '- 任务结束默认不会关闭应用，你可以接着自己用',
          '',
          '如果你愿意，我还可以把这份说明改写成更短的版本，或者按你的使用场景举例子。'
        ].join('\n')
      };
    }

    /* ── Mock voice front-desk flow (no microphone; emits voice_* events) ── */
    function emitVoiceState(state, extra) {
      st.voiceState = state;
      if (state === 'exited') st.voiceRunning = false;
      emit('voice_state', Object.assign({ running: state !== 'exited', state: state, language: st.voiceLanguage }, extra || {}));
    }
    function startVoiceFlow() {
      const scenario = st.voiceScenario || 'normal';
      st.voiceScenario = 'normal';
      const T1 = scenario === 'ask' ? '帮我算一下。' : '打开计算器，计算 12 + 34，告诉我结果';
      const T2 = '再打开夸克搜索冒险王';
      const S1 = scenario === 'ask'
        ? [{ tool: 'ask_user', summary: '你想计算什么算式呢？告诉我具体的数字，例如「12 + 34」。', ok: true, verified: false, elapsed_s: null }]
        : scenario === 'fail'
          ? [{ tool: 'open_app', summary: '尝试打开目标应用，未找到匹配的程序', ok: false, verified: false, elapsed_s: 0.92 },
             { tool: 'list_windows', summary: '检查桌面窗口，确认目标应用没有出现', ok: true, verified: true, elapsed_s: 0.38 }]
          : [{ tool: 'open_app', summary: '打开应用「计算器」，窗口已出现', ok: true, verified: true, elapsed_s: 1.04 },
             { tool: 'press_keys', summary: '在计算器中依次输入 12 + 34', ok: true, verified: true, elapsed_s: 0.78 },
             { tool: 'calculator_compute', summary: '计算 12 + 34，读取显示结果 46', ok: true, verified: true, elapsed_s: 0.36 },
             { tool: 'get_state', summary: '确认计算器显示 46，前台窗口正确', ok: true, verified: true, elapsed_s: 0.42 }];
      const S2 = scenario === 'long'
        ? [{ tool: 'get_state', summary: '查看当前桌面与正在使用的应用', ok: true, verified: true, elapsed_s: 0.36 },
           { tool: 'write_text', summary: '整理说明内容并写入结果', ok: true, verified: true, elapsed_s: 0.54 }]
        : [{ tool: 'open_app', summary: '打开夸克浏览器', ok: true, verified: true, elapsed_s: 1.12 },
           { tool: 'browser_open', summary: '在夸克中搜索「冒险王」', ok: true, verified: true, elapsed_s: 0.94 },
           { tool: 'browser_read', summary: '读取搜索结果页，确认结果与「冒险王」相关', ok: true, verified: true, elapsed_s: 0.68 }];
      const A1 = scenario === 'ask'
        ? { success: false, need_user: true, answer: '你想计算什么算式呢？告诉我具体的数字，例如「12 + 34」，我就打开计算器帮你算。', error: null }
        : scenario === 'fail'
          ? { success: false, need_user: false, answer: '很抱歉，没有找到这个应用，所以没能完成任务。\n\n可以确认一下应用名称，或者告诉我它大概安装在哪里，我再试一次。', error: 'open_app 失败：未找到匹配的应用' }
          : { success: true, need_user: false, answer: '已打开「计算器」并完成计算：\n\n**12 + 34 = 46**\n\n计算器窗口保持打开，方便你继续使用。', error: null };
      const A2 = scenario === 'long'
        ? { success: true, need_user: false, answer: longScript().answer, error: null }
        : { success: true, need_user: false, answer: '已在夸克浏览器中搜索「冒险王」，搜索结果页已打开。\n\n页面保持打开，你可以直接查看结果。', error: null };
      const sum = (steps) => Number(steps.reduce((n, s) => n + (Number(s.elapsed_s) || 0), 0).toFixed(2));
      // Schedules speech_started → partial* → voice_final relative to `base`; returns final time.
      const speak = (base, parts, finalText, finalExtra, onFinal) => {
        later(() => { if (st.voiceRunning) emit('voice_speech_started', {}); }, base);
        parts.forEach((text, i) => later(() => { if (st.voiceRunning) emit('voice_partial', { text: text }); }, base + 150 + i * 300));
        const finalAt = base + 150 + Math.max(0, parts.length - 1) * 300 + 220;
        later(() => {
          if (!st.voiceRunning) return;
          emit('voice_final', Object.assign({ text: finalText }, finalExtra || {}));
          if (onFinal) onFinal();
        }, finalAt);
        return finalAt;
      };
      const parts1 = scenario === 'ask' ? ['帮我', '帮我算', '帮我算一下'] : ['打开', '打开计算器，', '打开计算器，计算 12', '打开计算器，计算 12 + 34', T1];
      const parts2 = ['再打开', '再打开夸克', '再打开夸克搜索', '再打开夸克搜索冒险王', T2];

      emitVoiceState('connecting', { message: '正在连接语音前厅…' });
      later(() => {
        if (!st.voiceRunning) return;
        emitVoiceState('listening', { message: '正在听，请说话…' });
        later(() => { if (st.voiceRunning) runFirst(); }, 520);
      }, 430);

      function runFirst() {
        const final1At = speak(0, parts1, T1, { executing: true, queued: false }, () => {
          emit('voice_task_start', { task: T1 });
          emitVoiceState('executing', { task: T1, queued: 0, message: '正在执行语音任务…' });
        });
        const stepsStart = final1At + 140;
        S1.forEach((s, i) => later(() => {
          if (!st.voiceRunning) return;
          emit('voice_step', { turn: i + 1, tool: s.tool, summary: s.summary, ok: s.ok !== false, verified: !!s.verified, elapsed_s: s.elapsed_s == null ? null : s.elapsed_s });
        }, stepsStart + i * 520));
        // Deliberately keep task 1 running long enough for the user to interrupt with a second
        // sentence (→ queued) before the first answer lands (mirrors the real voice flow).
        const a1At = stepsStart + S1.length * 520 + 900;
        later(() => {
          if (!st.voiceRunning) return;
          emit('voice_answer', { task: T1, success: A1.success, answer: A1.answer, steps: S1.length, elapsed_s: sum(S1) || 0.6, error: A1.error, need_user: A1.need_user, model: st.settings.model });
        }, a1At);
        if (scenario === 'ask' || scenario === 'fail') {
          later(() => { if (st.voiceRunning) emitVoiceState('listening', { message: '正在听，请说话…' }); }, a1At + 320);
          return;
        }
        // Second utterance arrives while task 1 is executing → queued (position 1).
        const base2 = final1At + 420;
        speak(base2, parts2, T2, { executing: true, queued: true, position: 1 }, () => {
          emit('voice_queued', { text: T2, position: 1 });
        });
        const start2At = a1At + 360;
        later(() => {
          if (!st.voiceRunning) return;
          emit('voice_task_start', { task: T2 });
          emitVoiceState('executing', { task: T2, queued: 0, message: '正在执行语音任务…' });
        }, start2At);
        const steps2Start = start2At + 520;
        S2.forEach((s, i) => later(() => {
          if (!st.voiceRunning) return;
          emit('voice_step', { turn: i + 1, tool: s.tool, summary: s.summary, ok: s.ok !== false, verified: !!s.verified, elapsed_s: s.elapsed_s == null ? null : s.elapsed_s });
        }, steps2Start + i * 500));
        const a2At = steps2Start + S2.length * 500 + 380;
        later(() => {
          if (!st.voiceRunning) return;
          emit('voice_answer', { task: T2, success: A2.success, answer: A2.answer, steps: S2.length, elapsed_s: sum(S2), error: A2.error, need_user: A2.need_user, model: st.settings.model });
          later(() => { if (st.voiceRunning) emitVoiceState('listening', { message: '正在听，请说话…' }); }, 300);
        }, a2At);
      }
    }

    const invoke = async function (name, args) {
      const a = Array.isArray(args) ? args : [];
      switch (name) {
        case 'bootstrap': {
          await sleep(Math.max(40, Math.round(200 / st.speed)));
          return {
            ok: true,
            version: '0.2.1',
            app_name: '落子 Luozi v2',
            settings: Object.assign({}, st.settings),
            has_api_key: st.hasKey,
            allowed_models: ALLOWED.slice(),
            status: status(),
            history: st.history.slice(-5).map((h) => Object.assign({}, h)),
            paths: Object.assign({}, MOCK_PATHS),
            frozen: false,
            mock: true,
            compact: st.compact,
            voice: {
              running: st.voiceRunning,
              state: st.voiceRunning ? st.voiceState : 'idle',
              language: st.voiceLanguage
            }
          };
        }
        case 'poll_events': {
          const n = Number(a[0]) || 0;
          const events = st.events.filter((e) => e.id > n).map((e) => Object.assign({}, e));
          const next = events.length ? events[events.length - 1].id : n;
          return { ok: true, events: events, next: next, status: status() };
        }
        case 'run_task': {
          await sleep(Math.max(20, Math.round(70 / st.speed)));
          const text = String(a[0] == null ? '' : a[0]).trim();
          if (!text) return { ok: false, queued: false, position: 0, message: '请输入任务内容' };
          const busy = st.current !== null || st.queue.length > 0;
          st.queue.push(text);
          const position = busy ? st.queue.length : 0;
          emit('user', { task: text });
          if (busy) {
            emit('queued', { task: text, position: position });
            return { ok: true, queued: true, position: position, message: '已排队，当前任务完成后自动执行（前面还有 ' + position + ' 个）' };
          }
          scheduleTick(110);
          return { ok: true, queued: false, position: 0, message: '已收到，开始执行' };
        }
        case 'clear_history': {
          st.history = [];
          return { ok: true };
        }
        case 'get_status': return { ok: true, status: status() };
        case 'save_settings': {
          await sleep(Math.max(40, Math.round(430 / st.speed)));
          const p = a[0] && typeof a[0] === 'object' ? a[0] : {};
          const current = Object.assign({}, st.settings);
          const fail = (msg) => ({ ok: false, error: msg, settings: Object.assign({}, st.settings), has_api_key: st.hasKey });
          if ('model' in p) {
            if (ALLOWED.indexOf(String(p.model)) < 0) return fail('不支持的模型：' + p.model + '（可选：' + ALLOWED.join(', ') + '）');
            current.model = String(p.model);
          }
          if ('base_url' in p) {
            const b = String(p.base_url || '').trim().replace(/\/+$/, '');
            if (b && !/^https?:\/\//i.test(b)) return fail('Base URL 必须以 http:// 或 https:// 开头');
            current.base_url = b;
          }
          if ('keep_apps_open' in p) current.keep_apps_open = !!p.keep_apps_open;
          if ('max_steps' in p) {
            const n = Number(p.max_steps);
            if (!Number.isFinite(n) || n < 4 || n > 12) return fail('最大工具步数必须在 4–12 之间');
            current.max_steps = Math.round(n);
          }
          const newKey = p.api_key;
          if (p.clear_api_key) {
            st.hasKey = false;
          } else if (typeof newKey === 'string' && newKey.trim()) {
            if (newKey.trim().length < 8 || /\s/.test(newKey.trim())) return fail('API Key 格式看起来不正确');
            st.hasKey = true;
          }
          st.settings = current;
          return { ok: true, settings: Object.assign({}, current), has_api_key: st.hasKey };
        }
        case 'test_api': {
          await sleep(Math.max(120, Math.round(980 / st.speed)));
          if (st.testFailNext) {
            st.testFailNext = false;
            return { ok: false, message: '连接失败：HTTPSConnectionPool(host=maas.qianwenaiapi.com, port=443): 读取超时（演示）', latency_ms: 3020 };
          }
          if (!st.hasKey) return { ok: false, message: '尚未配置 API Key', latency_ms: null };
          const latency = Math.round(240 + Math.random() * 260);
          return { ok: true, message: '连接成功（HTTP 200，' + latency + ' ms）', latency_ms: latency };
        }
        case 'voice_start': {
          await sleep(Math.max(60, Math.round(520 / st.speed)));
          if (st.voiceFailNext) {
            st.voiceFailNext = false;
            return { ok: false, running: false, language: st.voiceLanguage, message: '启动语音前厅失败：未找到麦克风设备（演示）' };
          }
          const already = st.voiceRunning;
          if (!already) {
            st.voiceRunning = true;
            st.voiceState = 'connecting';
            startVoiceFlow();
          }
          return {
            ok: true, already_running: already, running: true, language: st.voiceLanguage,
            message: already ? '语音前厅已在运行（独立窗口）' : '语音前厅已启动（独立窗口）；按 Ctrl+C 停止'
          };
        }
        case 'set_compact': {
          await sleep(Math.max(20, Math.round(110 / st.speed)));
          const raw = a[0];
          const flag = typeof raw === 'string'
            ? ['1', 'true', 'yes', 'on'].indexOf(raw.trim().toLowerCase()) >= 0
            : !!raw;
          st.compact = flag;
          return { ok: true, compact: flag, width: 440, height: flag ? 360 : 700 };
        }
        case 'minimize': return { ok: true };
        case 'hide_window': return { ok: true };
        case 'show_window': return { ok: true };
        case 'open_data_dir': await sleep(90); return { ok: true, path: MOCK_PATHS.data };
        case 'quit_app': return { ok: true };
        default: throw new Error('Mock 未实现接口：' + name + '()');
      }
    };
    const has = function (name) {
      return ['bootstrap', 'poll_events', 'run_task', 'clear_history', 'get_status', 'save_settings', 'test_api',
        'voice_start', 'set_compact', 'minimize', 'hide_window', 'show_window', 'open_data_dir', 'quit_app'].indexOf(name) >= 0;
    };
    return {
      invoke: invoke,
      has: has,
      debug: {
        setSpeed: function (x) { const n = Number(x); if (Number.isFinite(n)) st.speed = Math.min(8, Math.max(0.25, n)); },
        failNext: function () { st.forceScenario = 'fail'; },
        askNext: function () { st.forceScenario = 'ask'; },
        longNext: function () { st.forceScenario = 'long'; },
        chatNext: function () { st.forceScenario = 'chat'; },
        calcNext: function () { st.forceScenario = 'calc'; },
        testFailNext: function () { st.testFailNext = true; },
        voiceFailNext: function () { st.voiceFailNext = true; },
        voiceLongNext: function () { st.voiceScenario = 'long'; },
        voiceFailAnswerNext: function () { st.voiceScenario = 'fail'; },
        voiceAskNext: function () { st.voiceScenario = 'ask'; },
        voiceExit: function () {
          if (!st.voiceRunning) return false;
          st.voiceRunning = false;
          st.voiceState = 'exited';
          emit('voice_exit', { running: false, code: 0, message: '语音前厅已停止' });
          return true;
        },
        voiceError: function (message) {
          if (!st.voiceRunning) return false;
          emitVoiceState('error', { message: String(message || '语音识别连接中断（演示）') });
          // The real voice process stops emitting after an error; freeze the mock flow so
          // the error state stays observable until voiceExit() is called.
          clearTimers();
          st.voiceRunning = true;
          st.voiceState = 'error';
          return true;
        },
        snapshot: function () {
          return {
            settings: Object.assign({}, st.settings), hasKey: st.hasKey, queue: st.queue.slice(), current: st.current,
            history: st.history.slice(), events: st.events.length,
            compact: st.compact, voiceRunning: st.voiceRunning, voiceState: st.voiceState, voiceLanguage: st.voiceLanguage
          };
        },
        reset: function () {
          clearTimers();
          st.settings = Object.assign({}, DEFAULT_SETTINGS);
          st.hasKey = true;
          st.history = [];
          st.events = [];
          st.nextId = 1;
          st.queue = [];
          st.current = null;
          st.forceScenario = null;
          st.testFailNext = false;
          st.voiceFailNext = false;
          st.voiceRunning = false;
          st.voiceState = 'idle';
          st.voiceScenario = 'normal';
          st.compact = false;
        }
      }
    };
  })();

  /* ── API bridge ───────────────────────────────────────────────────────── */
  function bridgeReady() {
    // `window.pywebview.api` may exist before AppApi methods are injected (pywebview on
    // WebView2 can be a tick late). Only treat the bridge as ready once `bootstrap` is
    // actually callable — otherwise we would race into a false "接口不可用" error.
    try {
      const api = window.pywebview && window.pywebview.api;
      return !!(api && typeof api.bootstrap === 'function');
    } catch (e) {
      return false;
    }
  }
  function hasApi(name) {
    if (S.mode === 'mock') return Mock.has(name);
    const api = window.pywebview && window.pywebview.api;
    return !!(api && typeof api[name] === 'function');
  }
  async function apiCall(name, ...args) {
    if (S.mode === 'mock') return Mock.invoke(name, args);
    const api = window.pywebview && window.pywebview.api;
    if (!api || typeof api[name] !== 'function') {
      const err = new Error('当前后端未提供接口 ' + name + '()');
      err.code = 'NO_API';
      throw err;
    }
    return await api[name](...args);
  }
  function bridgeWaitMs() {
    const proto = location.protocol;
    // Real app: pywebview serves the UI over its local HTTP server (http_server=True).
    // Packaged WebView2 may take several seconds on first launch before
    // window.pywebview.api is injected — be patient instead of falling back to mock.
    if (proto === 'http:' || proto === 'https:') return FORCE_REAL ? 11000 : 9000;
    // Opened straight from disk (file://): fall back to the mock preview quickly
    // unless real mode was explicitly requested.
    return FORCE_REAL ? 3000 : 380;
  }
  function waitForBridge(timeout) {
    return new Promise((resolve) => {
      if (bridgeReady()) return resolve(true);
      let settled = false;
      let timer = null;
      let iv = null;
      const cleanup = () => {
        if (timer) clearTimeout(timer);
        if (iv) clearInterval(iv);
        window.removeEventListener('pywebviewready', onReady);
      };
      const done = (value) => {
        if (settled) return;
        settled = true;
        cleanup();
        resolve(value);
      };
      const onReady = () => { if (bridgeReady()) done(true); };
      window.addEventListener('pywebviewready', onReady);
      timer = setTimeout(() => done(bridgeReady()), timeout);
      iv = setInterval(() => { if (bridgeReady()) done(true); }, 40);
    });
  }

  /* ── Safe rich-text rendering for answers ─────────────────────────────── */
  function inlineMd(line) {
    const codes = [];
    let s = esc(line);
    s = s.replace(/`([^`\n]+)`/g, (m, code) => {
      codes.push(code);
      return '\u0001' + (codes.length - 1) + '\u0001';
    });
    s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/__([^_\n]+)__/g, '<strong>$1</strong>');
    s = s.replace(/\u0001(\d+)\u0001/g, (m, idx) => '<code>' + codes[Number(idx)] + '</code>');
    return s;
  }
  function richText(raw) {
    const text = String(raw == null ? '' : raw)
      .replace(/\r\n?/g, '\n')
      .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '')
      .trim();
    if (!text) return '';
    const lines = text.split('\n');
    const out = [];
    let para = [];
    let list = null;
    const flushPara = () => {
      if (para.length) {
        out.push('<p>' + para.map(inlineMd).join('<br>') + '</p>');
        para = [];
      }
    };
    const flushList = () => {
      if (list) {
        out.push('<' + list.type + '>' + list.items.map((it) => '<li>' + inlineMd(it) + '</li>').join('') + '</' + list.type + '>');
        list = null;
      }
    };
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].replace(/\s+$/, '');
      const trimmed = line.trim();
      if (!trimmed) { flushPara(); flushList(); continue; }
      if (/^[-*_]{3,}$/.test(trimmed)) { flushPara(); flushList(); continue; }
      let m;
      if ((m = trimmed.match(/^#{1,4}\s+(.+)$/))) {
        flushPara(); flushList();
        out.push('<h4>' + inlineMd(m[1].replace(/^#+\s*/, '')) + '</h4>');
        continue;
      }
      if ((m = trimmed.match(/^(?:[-*•·])\s+(.+)$/))) {
        flushPara();
        if (!list || list.type !== 'ul') { flushList(); list = { type: 'ul', items: [] }; }
        list.items.push(m[1]);
        continue;
      }
      if ((m = trimmed.match(/^(\d{1,2})[.、)）]\s*(.+)$/))) {
        flushPara();
        if (!list || list.type !== 'ol') { flushList(); list = { type: 'ol', items: [] }; }
        list.items.push(m[2]);
        continue;
      }
      flushList();
      para.push(line);
    }
    flushPara(); flushList();
    return out.join('');
  }

  /* ── Event → state machine ────────────────────────────────────────────── */
  function isDone(card) {
    return card.state === 'done' || card.state === 'fail' || card.state === 'ask';
  }
  function cardById(id) {
    for (let i = 0; i < S.tasks.length; i++) if (S.tasks[i].id === id) return S.tasks[i];
    return null;
  }
  function findRunningCard() {
    for (let i = S.tasks.length - 1; i >= 0; i--) if (S.tasks[i].state === 'running') return S.tasks[i];
    return null;
  }
  function findActiveCard() {
    const running = findRunningCard();
    if (running) return running;
    for (let i = S.tasks.length - 1; i >= 0; i--) if (S.tasks[i].state === 'awaiting') return S.tasks[i];
    return null;
  }
  function newCard(task, state) {
    const card = {
      id: 'c' + (++S.cardSeq),
      task: String(task == null ? '' : task) || '当前任务',
      state: state || 'running',
      steps: [],
      answer: '',
      error: '',
      success: false,
      needUser: false,
      elapsed: null,
      stepsCount: null,
      trace: null,
      model: S.settings.model,
      startedAt: null,
      finishedAt: null,
      answerTs: null,
      answerId: null,
      ts: 0,
      stepsOpen: false,
      answerOpen: false,
      cleanup: '',
      fromBootstrap: false,
      demo: S.mode === 'mock'
    };
    S.tasks.push(card);
    S.newCardId = card.id;
    return card;
  }
  function trimHistory() {
    let excess = S.tasks.filter(isDone).length - MAX_COMPLETED;
    if (excess <= 0) return;
    S.tasks = S.tasks.filter((card) => {
      if (excess > 0 && isDone(card)) { excess -= 1; return false; }
      return true;
    });
  }
  function isClearedEvent(ev) {
    if (!S.clear) return false;
    // "清空历史" only clears completed *typed* tasks; voice records live in their own
    // panel and are always replayed so the compact voice window keeps its context.
    if (String(ev.type || '').indexOf('voice_') === 0) return false;
    const id = Number(ev.id);
    const ts = Number(ev.ts);
    if (!Number.isFinite(id) || !Number.isFinite(ts)) return false;
    return id <= S.clear.mark && ts <= S.clear.ts + 0.6;
  }
  function queueKey() { return S.queue.join('\u0001'); }

  /* ── Voice state helpers (voice_* events, v2.1) ───────────────────────── */
  function voiceHasRecords() {
    const v = S.voice;
    return !!(v && (v.partial || v.lastFinal || v.finals.length || v.tasks.length || v.queued.length));
  }
  function voiceLatestCard() {
    const ts = S.voice.tasks;
    return ts.length ? ts[ts.length - 1] : null;
  }
  function newVoiceCard(task, state) {
    const card = {
      id: 'v' + (++S.voiceSeq),
      task: String(task == null ? '' : task) || '语音任务',
      state: state || 'running',
      steps: [],
      answer: '',
      error: '',
      success: false,
      needUser: false,
      elapsed: null,
      stepsCount: null,
      model: S.settings.model,
      startedAt: now(),
      finishedAt: null,
      answerOpen: false,
      demo: S.mode === 'mock'
    };
    S.voice.tasks.push(card);
    return card;
  }
  function trimVoiceTasks() {
    const v = S.voice;
    const isActive = (c) => c.state === 'running' || c.state === 'awaiting';
    const completed = v.tasks.filter((c) => !isActive(c));
    const keep = {};
    completed.slice(-3).forEach((c) => { keep[c.id] = true; });
    v.tasks = v.tasks.filter((c) => isActive(c) || keep[c.id]);
  }
  function addVoiceQueued(task, position) {
    const text = String(task == null ? '' : task).trim();
    if (!text) return;
    const q = S.voice.queued;
    const raw = Number(position);
    const pos = Number.isFinite(raw) && raw > 0 ? raw : q.length + 1;
    const existing = q.find((x) => x.task === text);
    if (existing) { existing.position = pos; } else { q.push({ task: text, position: pos }); }
    q.sort((a, b) => a.position - b.position);
    if (q.length > 5) q.length = 5;
  }
  function removeVoiceQueued(task, shiftFallback) {
    const text = String(task == null ? '' : task).trim();
    const q = S.voice.queued;
    for (let i = 0; i < q.length; i++) {
      if (q[i].task === text) { q.splice(i, 1); return; }
    }
    if (shiftFallback && q.length) q.shift();
  }

  function handleEvent(ev, flags, replay) {
    if (!ev || typeof ev !== 'object') return;
    if (isClearedEvent(ev)) return;
    flags = flags || {};
    const type = String(ev.type || '');
    const id = Number.isFinite(Number(ev.id)) ? Number(ev.id) : null;
    switch (type) {
      case 'queued': {
        const task = String(ev.task || '');
        if (!task) break;
        const existing = S.queue.indexOf(task);
        if (existing >= 0) S.queue.splice(existing, 1);
        const rawPos = Number(ev.position);
        const pos = Number.isFinite(rawPos) && rawPos > 0 ? rawPos : S.queue.length + 1;
        S.queue.splice(Math.min(pos - 1, S.queue.length), 0, task);
        flags.queue = true;
        break;
      }
      case 'user': {
        // Submission log; cards are created optimistically by the UI or on `start`.
        break;
      }
      case 'start': {
        const task = String(ev.task || '');
        const qi = S.queue.indexOf(task);
        if (qi >= 0) { S.queue.splice(qi, 1); flags.queue = true; }
        let card = null;
        for (let i = 0; i < S.tasks.length; i++) {
          if (S.tasks[i].state === 'awaiting' && S.tasks[i].task === task) { card = S.tasks[i]; break; }
        }
        if (!card) card = newCard(task || S.currentTask || '当前任务', 'running');
        if (card.state === 'awaiting') { card.state = 'running'; card.startedAt = now(); }
        card.demo = S.mode === 'mock';
        S.serverRunning = true;
        S.currentTask = card.task;
        S.lastStartAt = now();
        if (!replay) { S.follow = true; S.smoothScroll = false; }
        flags.cards = true;
        break;
      }
      case 'step': {
        let card = null;
        for (let i = S.tasks.length - 1; i >= 0; i--) {
          const c = S.tasks[i];
          if ((c.state === 'running' || c.state === 'awaiting') && (!ev.task || c.task === ev.task)) { card = c; break; }
        }
        if (!card) card = findActiveCard();
        if (!card) card = newCard(String(ev.task || S.currentTask || '当前任务'), 'running');
        if (card.state === 'awaiting') { card.state = 'running'; card.startedAt = now(); }
        const elapsed = Number(ev.elapsed_s);
        card.steps.push({
          tool: String(ev.tool || ''),
          summary: String(ev.summary == null ? '' : ev.summary),
          ok: ev.ok !== false,
          verified: !!ev.verified,
          elapsed_s: ev.elapsed_s != null && Number.isFinite(elapsed) ? elapsed : null,
          turn: ev.turn == null ? null : ev.turn
        });
        S.newStepKey = card.id + ':' + (card.steps.length - 1);
        flags.cards = true;
        break;
      }
      case 'answer': {
        const task = String(ev.task || '');
        let card = null;
        for (let i = S.tasks.length - 1; i >= 0; i--) {
          const c = S.tasks[i];
          if ((c.state === 'running' || c.state === 'awaiting') && (!task || c.task === task)) { card = c; break; }
        }
        if (!card) card = findActiveCard();
        if (!card) {
          // Dedupe against cards hydrated from bootstrap.history after a failed first poll.
          const existing = S.tasks.filter((c) => isDone(c) && c.fromBootstrap && c.task === task).find((c) =>
            (task && c.answer === String(ev.answer || '')) || Math.abs((Number(c.answerTs) || 0) - (Number(ev.ts) || 0)) < 10
          );
          if (existing) {
            existing.fromBootstrap = false;
            existing.answerId = id;
            existing.answerTs = Number(ev.ts) || existing.answerTs;
            existing.stepsCount = Number.isFinite(Number(ev.steps)) ? Number(ev.steps) : existing.stepsCount;
            existing.error = ev.error == null ? '' : String(ev.error);
            existing.trace = ev.trace || existing.trace;
            flags.cards = true;
            break;
          }
          card = newCard(task || '任务', 'running');
        }
        const success = !!ev.success;
        const needUser = !!ev.need_user;
        card.task = task || card.task;
        card.state = success ? 'done' : (needUser ? 'ask' : 'fail');
        card.success = success;
        card.needUser = needUser;
        card.answer = String(ev.answer == null ? '' : ev.answer);
        card.error = ev.error == null ? '' : String(ev.error);
        card.elapsed = Number.isFinite(Number(ev.elapsed_s)) ? Number(ev.elapsed_s) : null;
        card.stepsCount = Number.isFinite(Number(ev.steps)) ? Number(ev.steps) : card.steps.length;
        card.trace = ev.trace || null;
        card.model = ev.model || S.settings.model;
        card.finishedAt = now();
        card.answerTs = Number.isFinite(Number(ev.ts)) ? Number(ev.ts) : now() / 1000;
        card.answerId = id;
        card.ts = card.answerTs;
        card.stepsOpen = false;
        card.answerOpen = false;
        card.cleanup = '';
        card.fromBootstrap = false;
        S.serverRunning = false;
        S.currentTask = null;
        trimHistory();
        if (!replay) {
          S.follow = true;
          S.smoothScroll = true;
          flags.answerInfo = { task: card.task, success: success, needUser: needUser, error: card.error };
        }
        flags.cards = true;
        break;
      }
      case 'cleanup': {
        const done = S.tasks.filter(isDone);
        const card = done.length ? done[done.length - 1] : null;
        if (card) {
          card.cleanup = String(ev.summary || '已清理本任务打开的应用');
          flags.cards = true;
          flags.cleanup = card.cleanup;
        }
        break;
      }
      case 'error': {
        const message = String(ev.message || ev.error || '未知错误');
        const card = findActiveCard();
        if (card) {
          card.state = 'fail';
          card.error = message;
          card.stepsCount = card.steps.length;
          card.finishedAt = now();
          card.answerId = id;
          card.answerTs = Number.isFinite(Number(ev.ts)) ? Number(ev.ts) : now() / 1000;
          card.ts = card.answerTs;
          trimHistory();
          if (!replay) { S.follow = true; S.smoothScroll = true; }
          flags.cards = true;
        }
        flags.errorMsg = message;
        S.serverRunning = false;
        S.currentTask = null;
        break;
      }
      case 'status': {
        const st = ev.status && typeof ev.status === 'object' ? ev.status : ev;
        if (Array.isArray(st.queue)) { S.queue = st.queue.map((t) => String(t)); flags.queue = true; }
        if (typeof st.running === 'boolean') S.serverRunning = st.running;
        if (st.current_task) S.currentTask = String(st.current_task);
        flags.chrome = true;
        break;
      }

      /* ── Voice front-desk events (v2.1) ──────────────────────────────── */
      case 'voice_state': {
        const v = S.voice;
        const prevState = v.state;
        const prevRunning = v.running;
        if (typeof ev.running === 'boolean') v.running = ev.running;
        let nextState = String(ev.state || v.state || 'idle');
        if (nextState === 'stopped') nextState = 'exited';
        if (nextState === 'exited') v.running = false;
        if (!v.running && nextState !== 'error' && nextState !== 'exited') nextState = 'idle';
        v.state = nextState;
        if (ev.language) v.language = String(ev.language);
        if (ev.message != null) v.message = String(ev.message);
        if (nextState !== 'listening' && nextState !== 'executing') {
          v.partial = '';
          v.speechActive = false;
        }
        if (nextState === 'error' && prevState !== 'error') {
          flags.voiceError = v.message || '语音前厅出错';
        }
        if (nextState === 'exited' && prevRunning && !replay) flags.voiceExit = true;
        flags.voice = true;
        break;
      }
      case 'voice_speech_started': {
        const v = S.voice;
        v.partial = '';
        v.speechActive = true;
        if (!v.running) v.running = true;
        // Don't hide a reported voice error behind the next speech event.
        if (v.state !== 'executing' && v.state !== 'error') v.state = 'listening';
        flags.voice = true;
        break;
      }
      case 'voice_partial': {
        const v = S.voice;
        v.partial = String(ev.text == null ? '' : ev.text);
        v.speechActive = true;
        if (!v.running) v.running = true;
        if (v.state === 'idle' || v.state === 'exited' || v.state === 'connecting') v.state = 'listening';
        flags.voice = true;
        break;
      }
      case 'voice_final': {
        const v = S.voice;
        const text = String(ev.text == null ? '' : ev.text).trim();
        v.partial = '';
        v.speechActive = false;
        if (text) {
          v.lastFinal = text;
          v.lastFinalExecuting = !!ev.executing;
          v.lastFinalQueued = !!ev.queued;
          v.lastFinalIgnored = !!ev.ignored;
          v.finals.push({
            text: text, ts: now() / 1000, executing: !!ev.executing, queued: !!ev.queued,
            position: Number.isFinite(Number(ev.position)) ? Number(ev.position) : null, ignored: !!ev.ignored
          });
          if (v.finals.length > VOICE_KEEP_FINALS) v.finals.shift();
          if (ev.queued) addVoiceQueued(text, ev.position);
        }
        flags.voice = true;
        break;
      }
      case 'voice_queued': {
        const text = String(ev.text == null ? '' : ev.text).trim();
        if (text) addVoiceQueued(text, ev.position);
        flags.voice = true;
        break;
      }
      case 'voice_task_start': {
        const v = S.voice;
        const task = String(ev.task || v.lastFinal || '语音任务').trim() || '语音任务';
        removeVoiceQueued(task, true);
        let card = null;
        for (let i = v.tasks.length - 1; i >= 0; i--) {
          if (v.tasks[i].state === 'awaiting' && v.tasks[i].task === task) { card = v.tasks[i]; break; }
        }
        if (!card) card = newVoiceCard(task, 'running');
        card.state = 'running';
        card.demo = S.mode === 'mock';
        if (!card.startedAt) card.startedAt = now();
        v.current = card.id;
        if (!v.running) v.running = true;
        v.state = 'executing';
        if (v.lastFinal === task) { v.lastFinalQueued = false; v.lastFinalExecuting = true; }
        flags.voice = true;
        break;
      }
      case 'voice_step': {
        const v = S.voice;
        const evTask = ev.task == null ? '' : String(ev.task);
        let card = null;
        for (let i = v.tasks.length - 1; i >= 0; i--) {
          const c = v.tasks[i];
          if ((c.state === 'running' || c.state === 'awaiting') && (!evTask || c.task === evTask)) { card = c; break; }
        }
        if (!card) {
          for (let i = v.tasks.length - 1; i >= 0; i--) {
            if (v.tasks[i].state === 'running' || v.tasks[i].state === 'awaiting') { card = v.tasks[i]; break; }
          }
        }
        // Handles payloads without `task` (the real voice.py only sends tool/summary/...).
        if (!card) card = newVoiceCard(evTask || v.lastFinal || '语音任务', 'running');
        if (card.state === 'awaiting') { card.state = 'running'; if (!card.startedAt) card.startedAt = now(); }
        const elapsed = Number(ev.elapsed_s);
        card.steps.push({
          tool: String(ev.tool || ''),
          summary: String(ev.summary == null ? '' : ev.summary),
          ok: ev.ok !== false,
          verified: !!ev.verified,
          elapsed_s: ev.elapsed_s != null && Number.isFinite(elapsed) ? elapsed : null,
          turn: ev.turn == null ? null : ev.turn
        });
        v.state = 'executing';
        flags.voice = true;
        break;
      }
      case 'voice_answer': {
        const v = S.voice;
        const task = String(ev.task == null ? '' : ev.task).trim();
        let card = null;
        for (let i = v.tasks.length - 1; i >= 0; i--) {
          const c = v.tasks[i];
          if ((c.state === 'running' || c.state === 'awaiting') && (!task || c.task === task)) { card = c; break; }
        }
        if (!card) {
          for (let i = v.tasks.length - 1; i >= 0; i--) {
            if (v.tasks[i].state === 'running' || v.tasks[i].state === 'awaiting') { card = v.tasks[i]; break; }
          }
        }
        if (!card) card = newVoiceCard(task || '语音任务', 'running');
        const success = !!ev.success;
        const needUser = !!ev.need_user;
        card.task = task || card.task;
        card.state = success ? 'done' : (needUser ? 'ask' : 'fail');
        card.success = success;
        card.needUser = needUser;
        card.answer = String(ev.answer == null ? '' : ev.answer);
        card.error = ev.error == null ? '' : String(ev.error);
        card.elapsed = Number.isFinite(Number(ev.elapsed_s)) ? Number(ev.elapsed_s) : null;
        card.stepsCount = Number.isFinite(Number(ev.steps)) ? Number(ev.steps) : card.steps.length;
        card.model = ev.model || S.settings.model;
        card.finishedAt = now();
        card.answerOpen = false;
        if (v.lastFinal === card.task) { v.lastFinalQueued = false; v.lastFinalExecuting = false; }
        removeVoiceQueued(card.task, false);
        if (v.current === card.id) v.current = null;
        v.lastAnswer = {
          id: card.id, task: card.task, success: success, needUser: needUser, error: card.error,
          answer: card.answer, elapsed: card.elapsed, steps: card.stepsCount, at: now()
        };
        if (v.running) v.state = v.queued.length ? 'executing' : 'listening';
        trimVoiceTasks();
        S.compactForceScroll = true;
        flags.voice = true;
        flags.voiceAnswer = { task: card.task, success: success, needUser: needUser, error: card.error };
        break;
      }
      case 'voice_exit': {
        const v = S.voice;
        const wasRunning = v.running;
        v.running = false;
        v.state = 'exited';
        v.partial = '';
        v.speechActive = false;
        v.queued = [];
        v.current = null;
        v.exitCode = ev.code == null ? null : ev.code;
        if (ev.message) v.message = String(ev.message);
        else if (!v.message) v.message = '语音前厅已停止';
        if (!replay && wasRunning) flags.voiceExit = true;
        flags.voice = true;
        break;
      }
      default:
        // Unknown event types are ignored on purpose (forward compatible).
        break;
    }
  }

  function applyStatus(st, ctx) {
    if (!st || typeof st !== 'object') return;
    ctx = ctx || {};
    S.status = {
      running: !!st.running,
      current_task: st.current_task == null ? null : String(st.current_task),
      queue_len: Number(st.queue_len) || 0,
      queue: Array.isArray(st.queue) ? st.queue.map((t) => String(t)) : null,
      history_len: Number(st.history_len) || 0
    };
    S.serverRunning = !!st.running;
    S.currentTask = S.status.current_task;
    const freshEnough = ctx.fromInitial || (S.pollStartedAt >= S.lastSubmitAt && !S.submitting);
    if (Array.isArray(st.queue) && freshEnough) {
      // A task that we already show as an optimistic "awaiting" card may briefly appear
      // in status.queue before the worker pops it — don't also list it as queued.
      const awaiting = S.tasks.filter((c) => c.state === 'awaiting').map((c) => c.task);
      const next = [];
      for (let i = 0; i < st.queue.length; i++) {
        const t = String(st.queue[i]);
        const idx = awaiting.indexOf(t);
        if (idx >= 0) { awaiting.splice(idx, 1); continue; }
        next.push(t);
      }
      S.queue = next;
    }
  }

  /* ── Bootstrap hydration ──────────────────────────────────────────────── */
  function normalizeSettings(raw) {
    const out = Object.assign({}, DEFAULT_SETTINGS);
    if (raw && typeof raw === 'object') {
      out.model = String(raw.model || out.model);
      out.base_url = String(raw.base_url || '');
      out.keep_apps_open = raw.keep_apps_open !== false;
      out.max_steps = clampInt(raw.max_steps, 4, 12, 8);
    }
    return out;
  }

  function historyEntryToCard(h) {
    const needUser = !!h.need_user;
    const ts = Number(h.ts) || 0;
    return {
      id: 'h' + (++S.cardSeq),
      task: String(h.task || '任务'),
      state: h.success ? 'done' : (needUser ? 'ask' : 'fail'),
      steps: [],
      answer: String(h.answer == null ? '' : h.answer),
      error: h.error == null ? '' : String(h.error),
      success: !!h.success,
      needUser: needUser,
      elapsed: Number.isFinite(Number(h.elapsed_s)) ? Number(h.elapsed_s) : null,
      stepsCount: Number.isFinite(Number(h.steps)) ? Number(h.steps) : 0,
      trace: h.trace || null,
      model: h.model || S.settings.model,
      startedAt: null,
      finishedAt: ts ? ts * 1000 : now(),
      answerTs: ts || null,
      answerId: null,
      ts: ts,
      stepsOpen: false,
      answerOpen: false,
      cleanup: '',
      fromBootstrap: true,
      demo: S.mode === 'mock'
    };
  }

  function mergeBootHistory() {
    const hist = Array.isArray(S.bootHistory) ? S.bootHistory : [];
    if (!hist.length) return;
    const missing = [];
    for (let i = 0; i < hist.length; i++) {
      const h = hist[i];
      if (!h || !h.task) continue;
      const hTs = Number(h.ts) || 0;
      const hAnswer = String(h.answer == null ? '' : h.answer);
      const matched = S.tasks.some((c) => isDone(c) && c.task === String(h.task) && (
        (c.answerId != null && hTs > 0 && Math.abs((Number(c.answerTs) || 0) - hTs) < 15) ||
        (hAnswer && c.answer === hAnswer)
      ));
      if (!matched) missing.push(h);
    }
    if (!missing.length) return;
    const seen = {};
    const add = [];
    for (let i = 0; i < missing.length; i++) {
      const card = historyEntryToCard(missing[i]);
      const key = card.task + '|' + (card.answerTs || 0).toFixed(2);
      if (seen[key]) continue;
      seen[key] = true;
      add.push(card);
    }
    if (!add.length) return;
    // If tasks were replayed from events, missing history entries are older than them.
    S.tasks = S.tasks.length ? add.concat(S.tasks) : add;
    trimHistory();
  }

  function hydrateFromBootstrap() {
    S.tasks = [];
    const hist = Array.isArray(S.bootHistory) ? S.bootHistory : [];
    for (let i = 0; i < hist.length; i++) if (hist[i] && hist[i].task) S.tasks.push(historyEntryToCard(hist[i]));
    trimHistory();
    const st = S.bootStatus;
    if (st && typeof st === 'object') {
      applyStatus(st, { fromInitial: true });
      if (st.running && st.current_task) {
        const card = newCard(String(st.current_task), 'running');
        card.startedAt = now();
        if (Array.isArray(st.queue)) S.queue = st.queue.slice();
        const qi = S.queue.indexOf(card.task);
        if (qi >= 0) S.queue.splice(qi, 1);
      }
    }
  }

  function normalizePoll(res) {
    const eventsOut = [];
    let raw = [];
    if (Array.isArray(res)) raw = res;
    else if (res && Array.isArray(res.events)) raw = res.events;
    let maxId = S.cursor;
    for (let i = 0; i < raw.length; i++) {
      const e = raw[i];
      if (!e || typeof e !== 'object') continue;
      let id = Number(e.id);
      if (!Number.isFinite(id)) id = Number(e.seq);
      if (!Number.isFinite(id)) id = S.cursor + i + 1;
      if (id > maxId) maxId = id;
      eventsOut.push(Object.assign({}, e, { id: id }));
    }
    let nextVal;
    if (res && !Array.isArray(res)) {
      if (res.next != null) nextVal = Number(res.next);
      else if (res.last_seq != null) nextVal = Number(res.last_seq);
      else if (res.cursor != null) nextVal = Number(res.cursor);
    }
    if (!Number.isFinite(nextVal)) nextVal = eventsOut.length ? maxId : S.cursor;
    nextVal = Math.max(S.cursor, nextVal);
    return {
      events: eventsOut,
      next: nextVal,
      status: res && !Array.isArray(res) && res.status && typeof res.status === 'object' ? res.status : null
    };
  }

  /* ── Toast + announcements ────────────────────────────────────────────── */
  function toast(text, type, ms, opts) {
    type = type || 'info';
    opts = opts || {};
    const box = els.toasts;
    if (!box) return;
    const node = document.createElement('div');
    node.className = 'toast';
    node.dataset.type = type;
    node.setAttribute('role', type === 'error' ? 'alert' : 'status');
    const ico = { success: 'check', error: 'alert-circle', warn: 'alert-triangle', info: 'info', queue: 'list', voice: 'wave' }[type] || 'info';
    let html = '<span class="toast__ico" aria-hidden="true">' + icon(ico) + '</span><span class="toast__text">' + esc(text);
    if (opts.detail) html += '<span style="display:block;margin-top:1px;font-size:10px;opacity:.64;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:250px">' + esc(opts.detail) + '</span>';
    html += '</span><button class="toast__x" type="button" aria-label="关闭提示">' + icon('x') + '</button>';
    node.innerHTML = html;
    box.appendChild(node);
    while (box.children.length > 3) box.removeChild(box.firstElementChild);
    let removed = false;
    const remove = () => {
      if (removed) return;
      removed = true;
      node.classList.add('is-leaving');
      setTimeout(() => { try { node.remove(); } catch (e) { /* ignore */ } }, 280);
    };
    const x = node.querySelector('.toast__x');
    if (x) x.addEventListener('click', remove);
    const ttl = Number.isFinite(Number(ms)) ? Number(ms) : (type === 'error' ? 5200 : 3200);
    setTimeout(remove, ttl);
  }
  function announce(text) {
    if (!els.srLive) return;
    els.srLive.textContent = '';
    setTimeout(() => { try { els.srLive.textContent = String(text || ''); } catch (e) { /* ignore */ } }, 30);
  }

  /* ── Feed rendering ───────────────────────────────────────────────────── */
  function emptyHtml() {
    const keepText = S.settings.keep_apps_open ? '任务结束不自动关闭应用' : '任务结束自动清理应用';
    return '<section class="empty" aria-label="开始使用">' +
      '<p class="empty__kicker">' + icon('sparkles') + '随时待命 · 等你开口</p>' +
      '<h2 class="empty__title">把第一件小事，交给落子。</h2>' +
      '<p class="empty__desc">说清你想要的结果，它会打开应用、点击输入，再把答案带回来。</p>' +
      '<div class="flow" aria-hidden="true">' +
        '<div class="flow__item"><span class="flow__idx">01</span><b>说出任务</b><em>一句话描述目标</em></div>' +
        '<div class="flow__item"><span class="flow__idx">02</span><b>逐步执行</b><em>每一步都看得见</em></div>' +
        '<div class="flow__item"><span class="flow__idx">03</span><b>带回答复</b><em>结果清晰呈现</em></div>' +
      '</div>' +
      '<div class="empty__foot">' + icon('shield') + '<span>全程可见 · ' + keepText + ' · 随时可以继续排队</span></div>' +
    '</section>';
  }

  function stateBadge(card) {
    const map = {
      awaiting: { cls: 'awaiting', ico: null, text: '准备中' },
      running: { cls: 'running', ico: null, text: '执行中' },
      done: { cls: 'done', ico: 'check', text: '已完成' },
      fail: { cls: 'fail', ico: 'alert-triangle', text: '未能完成' },
      ask: { cls: 'ask', ico: 'help', text: '需要补充' }
    };
    const m = map[card.state] || map.done;
    const icoHtml = m.ico ? icon(m.ico) : '<span class="state-spinner" aria-hidden="true"></span>';
    return '<span class="state-badge state-badge--' + m.cls + '">' + icoHtml + '<span>' + m.text + '</span></span>';
  }

  function taskMetaHtml(card) {
    if (card.state === 'awaiting') {
      return '<span class="task__meta">' + icon('clock') + '<span>准备中</span></span>';
    }
    if (card.state === 'running') {
      const parts = ['<span data-timer="' + card.id + '">' + fmtClock(now() - (card.startedAt || now())) + '</span>'];
      if (card.steps.length) parts.push('<span>' + card.steps.length + ' 步</span>');
      return '<span class="task__meta">' + icon('clock') + parts.join('<span class="sep">·</span>') + '</span>';
    }
    const parts = [];
    const n = card.stepsCount == null ? 0 : card.stepsCount;
    if (n > 0) parts.push('<span>' + n + ' 步</span>');
    if (card.elapsed != null && !(card.elapsed === 0 && card.state === 'ask')) parts.push('<span>' + esc(fmtDur(card.elapsed)) + '</span>');
    if (!parts.length) parts.push('<span>已结束</span>');
    return '<span class="task__meta">' + parts.join('<span class="sep">·</span>') + '</span>';
  }

  function toolChipHtml(tool) {
    const meta = TOOL_META[tool] || { label: '工具', icon: 'terminal' };
    return '<span class="step__tool">' + icon(meta.icon) + '<span class="cn">' + esc(meta.label) + '</span>' +
      '<span aria-hidden="true">·</span><code>' + esc(tool || 'step') + '</code></span>';
  }

  function stepsHtml(card) {
    let h = '<div class="task__steps"><ol class="steps" aria-label="执行步骤">';
    for (let i = 0; i < card.steps.length; i++) {
      const st = card.steps[i];
      const ok = st.ok !== false;
      const verified = !!st.verified;
      const isAsk = st.tool === 'ask_user';
      const nodeIco = isAsk ? 'help' : (ok ? (verified ? 'check' : 'dot') : 'x');
      const isNew = S.newStepKey === card.id + ':' + i;
      h += '<li class="step' + (isNew ? ' step--new' : '') + '" data-ok="' + (ok ? 'true' : 'false') + '" data-verified="' + (verified ? 'true' : 'false') + '"' + (isAsk ? ' data-kind="ask"' : '') + '>';
      h += '<span class="step__node" aria-hidden="true">' + icon(nodeIco) + '</span>';
      h += '<div class="step__body"><div class="step__row">';
      h += '<p class="step__summary" title="' + esc(st.summary) + '">' + esc(st.summary || '（无摘要）') + '</p>';
      if (st.elapsed_s != null) h += '<span class="step__dur">' + esc(fmtDur(st.elapsed_s)) + '</span>';
      h += '</div><div class="step__sub">' + toolChipHtml(st.tool);
      if (isAsk) {
        h += '<span class="flag flag--unverified">' + icon('help') + '等待补充</span>';
      } else {
        if (ok) h += '<span class="flag flag--ok">' + icon('check') + '成功</span>';
        else h += '<span class="flag flag--fail">' + icon('x') + '失败</span>';
        if (verified) h += '<span class="flag flag--verified">' + icon('shield') + '已验证</span>';
        else h += '<span class="flag flag--unverified">未验证</span>';
      }
      h += '</div></div></li>';
    }
    h += '</ol></div>';
    return h;
  }

  function answerHtml(card) {
    const fail = card.state === 'fail';
    const ask = card.state === 'ask';
    const cls = fail ? ' answer--fail' : ask ? ' answer--ask' : '';
    const mark = fail ? (card.answer ? 'alert-triangle' : 'x') : ask ? 'help' : 'sparkles';
    const label = fail ? (card.answer ? '落子的说明' : '未能完成') : ask ? '落子想确认一下' : '落子的答复';
    const raw = card.answer || '';
    const hasBody = !!raw.trim();
    let h = '<section class="answer' + cls + '" aria-label="' + esc(label) + '">';
    h += '<div class="answer__head"><span class="answer__mark" aria-hidden="true">' + icon(mark) + '</span><span class="answer__label">' + label + '</span>';
    if (card.model) h += '<span class="answer__time" title="Planner 模型">' + esc(card.model) + '</span>';
    if (hasBody) {
      const copied = S.copyCardId === card.id;
      h += '<button class="answer__copy' + (copied ? ' is-done' : '') + '" type="button" data-action="copy-answer" data-card="' + card.id + '" title="' + (copied ? '已复制' : '复制答复') + '" aria-label="复制答复">' + icon(copied ? 'check' : 'copy') + '</button>';
    }
    h += '</div>';
    if (hasBody) {
      h += '<div class="answer__body" data-answer-body="' + card.id + '">' + richText(raw) + '</div>';
      h += '<button class="answer__more" type="button" data-action="toggle-answer" data-card="' + card.id + '" aria-expanded="' + (card.answerOpen ? 'true' : 'false') + '" hidden>' + icon('chevron-down') + '<span>' + (card.answerOpen ? '收起' : '展开全文') + '</span></button>';
    } else if (!card.error) {
      const text = fail ? '任务没有完成，但落子没有留下更多说明。可以展开步骤查看执行过程。' : '任务已完成。';
      h += '<div class="answer__body">' + richText(text) + '</div>';
    }
    if (card.error) h += '<div class="answer__error">' + icon('alert-circle') + '<span>' + esc(card.error) + '</span></div>';
    if (ask && !card.error) h += '<div class="answer__hint">' + icon('info') + '<span>补充信息后，重新提交任务即可继续。</span></div>';
    h += '</section>';
    return h;
  }

  function taskFootHtml(card) {
    const count = card.steps.length || (card.stepsCount || 0);
    let h = '';
    if (card.steps.length > 0) {
      h += '<button class="steps-toggle" type="button" data-action="toggle-steps" data-card="' + card.id + '" aria-expanded="' + (card.stepsOpen ? 'true' : 'false') + '" title="' + (card.stepsOpen ? '收起执行步骤' : '查看执行步骤') + '">' +
        icon('list') + '<span>' + (card.stepsOpen ? '收起步骤' : '执行步骤') + '</span><span class="steps-toggle__n">' + count + '</span>' + icon('chevron-down', 'chev') + '</button>';
    }
    if (card.cleanup) {
      h += '<span class="task__note task__note--cleanup" title="' + esc(card.cleanup) + '">' + icon('clean') + '<span>' + esc(card.cleanup) + '</span></span>';
    }
    if (S.mode === 'mock') h += '<span class="task__demo" title="演示模式：仅模拟执行，不会真实操作电脑">演示模拟</span>';
    if (!h) return '';
    return '<div class="task__foot">' + h + '</div>';
  }

  function taskCardHtml(card) {
    const running = card.state === 'running';
    const awaiting = card.state === 'awaiting';
    const done = isDone(card);
    const animate = S.newCardId === card.id;
    let h = '<article class="task' + (animate ? ' task--enter' : '') + '" data-state="' + card.state + '" data-card="' + card.id + '" aria-label="任务：' + esc(card.task) + '">';
    h += '<div class="task__head">' + stateBadge(card) + taskMetaHtml(card) + '</div>';
    h += '<h3 class="task__title" title="' + esc(card.task) + '">' + esc(card.task) + '</h3>';
    if (running || awaiting) {
      if (card.steps.length > 0) h += stepsHtml(card);
      if (awaiting && card.steps.length === 0) {
        h += '<div class="task__skeleton" aria-hidden="true"><span class="sk-line sk-line--a"></span><span class="sk-line sk-line--b"></span></div>';
      }
      const thinkText = awaiting ? '正在启动执行…' : (card.steps.length ? '落子正在思考下一步…' : '落子正在理解任务…');
      h += '<div class="task__thinking"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span><span>' + thinkText + '</span>' +
        (running ? '<em data-timer="' + card.id + '">' + fmtClock(now() - (card.startedAt || now())) + '</em>' : '') + '</div>';
    }
    if (done) {
      if (card.stepsOpen && card.steps.length > 0) h += stepsHtml(card);
      h += answerHtml(card);
      h += taskFootHtml(card);
    }
    h += '</article>';
    return h;
  }

  function connBannerHtml() {
    return '<div class="conn-banner" role="status">' + icon('alert-circle') +
      '<span>与本地服务的连接中断，正在自动重试…</span><button type="button" data-action="retry-poll">立即重试</button></div>';
  }

  function renderFeedBar() {
    if (!els.feedBar) return;
    const completed = S.tasks.filter(isDone).length;
    if (completed === 0) {
      els.feedBar.hidden = true;
      return;
    }
    els.feedBar.hidden = false;
    if (els.feedBarCount) els.feedBarCount.textContent = completed + ' / ' + MAX_COMPLETED;
    if (els.btnClearHistory) els.btnClearHistory.disabled = !!S.clearing;
  }

  function hydrateAnswerClamps() {
    const bodies = $$('.answer__body[data-answer-body]');
    for (let i = 0; i < bodies.length; i++) {
      const body = bodies[i];
      const id = body.getAttribute('data-answer-body');
      const card = cardById(id);
      if (!card) continue;
      const answerEl = body.parentElement;
      const more = answerEl ? answerEl.querySelector('.answer__more') : null;
      body.classList.remove('is-clamped');
      const full = body.scrollHeight;
      const overflow = full > 188;
      S.answerOverflow[id] = overflow;
      if (!more) continue;
      if (!overflow) { more.hidden = true; continue; }
      more.hidden = false;
      if (card.answerOpen) {
        body.classList.remove('is-clamped');
        more.setAttribute('aria-expanded', 'true');
        const span = more.querySelector('span');
        if (span) span.textContent = '收起';
      } else {
        body.classList.add('is-clamped');
        more.setAttribute('aria-expanded', 'false');
        const span = more.querySelector('span');
        if (span) span.textContent = '展开全文 · ' + String(card.answer || '').length + ' 字';
      }
    }
  }

  function scrollFeedToBottom(behavior) {
    const feed = els.feed;
    if (!feed) return;
    const b = behavior === 'smooth' && !prefersReduced() ? 'smooth' : 'auto';
    try {
      feed.scrollTo({ top: feed.scrollHeight, behavior: b });
    } catch (e) {
      feed.scrollTop = feed.scrollHeight;
    }
  }

  function renderFeed(opts) {
    opts = opts || {};
    const feed = els.feed;
    const inner = els.feedInner;
    if (!feed || !inner) return;
    const preserve = opts.preserve !== false;
    const prevTop = feed.scrollTop;
    const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 96;
    const completed = S.tasks.filter(isDone);
    const isEmpty = S.tasks.length === 0;
    let html = '';
    if (S.offline) html += connBannerHtml();
    if (isEmpty) html += emptyHtml();
    for (let i = 0; i < S.tasks.length; i++) html += taskCardHtml(S.tasks[i]);
    feed.classList.toggle('is-empty', isEmpty && !S.offline);
    inner.innerHTML = html;
    renderFeedBar();
    hydrateAnswerClamps();
    const force = S.follow;
    S.follow = false;
    const smooth = S.smoothScroll;
    S.smoothScroll = false;
    if (force) {
      scrollFeedToBottom(smooth ? 'smooth' : 'auto');
    } else if (preserve && nearBottom) {
      feed.scrollTop = feed.scrollHeight;
    } else if (preserve) {
      feed.scrollTop = Math.min(prevTop, Math.max(0, feed.scrollHeight - feed.clientHeight));
    }
    S.newCardId = null;
    S.newStepKey = null;
  }

  function renderQueue() {
    const tray = els.queueTray;
    if (!tray) return;
    const items = S.queue;
    if (!items.length) {
      tray.hidden = true;
      if (els.queueList) els.queueList.innerHTML = '';
      return;
    }
    tray.hidden = false;
    if (els.queueCount) els.queueCount.textContent = String(items.length);
    let html = '';
    for (let i = 0; i < items.length; i++) {
      html += '<li class="queue__item"><span class="queue__n">' + pad2(i + 1) + '</span><span class="queue__text" title="' + esc(items[i]) + '">' + esc(items[i]) + '</span></li>';
    }
    if (els.queueList) els.queueList.innerHTML = html;
  }

  /* ── Chrome (pill / brand / footer / composer hints) ──────────────────── */
  function phaseInfo() {
    const active = findActiveCard();
    const queueN = S.queue.length;
    if (S.offline) return { phase: 'offline', active: active, queueN: queueN };
    if (active || S.serverRunning) return { phase: 'running', active: active, queueN: queueN };
    if (queueN > 0) return { phase: 'queued', active: null, queueN: queueN };
    return { phase: 'idle', active: null, queueN: 0 };
  }

  function renderChrome() {
    const info = phaseInfo();
    const phase = info.phase;
    const active = info.active;
    const queueN = info.queueN;
    const busy = phase === 'running' || phase === 'queued';
    els.app.dataset.phase = phase;
    els.app.dataset.busy = busy ? 'true' : 'false';
    els.app.dataset.offline = S.offline ? 'true' : 'false';

    let pillText = '空闲 · 随时待命';
    if (phase === 'offline') pillText = '连接中断 · 正在重试';
    else if (phase === 'running') {
      const parts = [];
      if (active && active.state === 'running' && active.steps.length) parts.push(active.steps.length + ' 步');
      if (queueN) parts.push('排队 ' + queueN);
      if (parts.length) pillText = '执行中 · ' + parts.join(' · ');
      else pillText = active && active.state === 'awaiting' ? '执行中 · 正在启动' : '执行中';
    } else if (phase === 'queued') pillText = '排队 ' + queueN + ' · 即将开始';
    els.statusPill.dataset.state = phase;
    els.statusText.textContent = pillText;

    els.brandState.dataset.state = phase;
    els.brandStateText.textContent = phase === 'offline' ? '离线' : phase === 'running' ? '执行中' : phase === 'queued' ? '排队中' : '在线';
    els.brandState.title = phase === 'offline' ? '本地服务连接中断' : phase === 'running' ? '落子正在执行任务' : phase === 'queued' ? '有任务等待执行' : '本地服务在线';
    if (S.compact) {
      // Compact titlebar reflects the voice front-desk, not the typed task queue.
      const vs = voiceStatusInfo();
      const bstate = S.offline ? 'offline' : (S.voice.running ? (S.voice.state === 'executing' ? 'queued' : 'running') : (S.voice.state === 'error' ? 'offline' : 'idle'));
      els.brandState.dataset.state = bstate;
      els.brandStateText.textContent = S.offline ? '离线'
        : S.voice.running ? (S.voice.state === 'executing' ? '执行中' : '语音中')
          : (S.voice.state === 'error' ? '离线' : '在线');
      els.brandState.title = S.offline ? '本地服务连接中断'
        : S.voice.running ? ('语音前厅：' + (vs.text || '运行中'))
          : S.voice.state === 'error' ? '语音前厅出错' : '本地服务在线';
    }

    els.footerModelText.textContent = S.settings.model || '—';
    els.footerModel.title = '当前 Planner 模型：' + (S.settings.model || '—');
    const keep = !!S.settings.keep_apps_open;
    els.footerKeep.dataset.keep = keep ? 'true' : 'false';
    els.footerKeepText.textContent = keep ? '任务结束不自动关应用' : '任务结束自动清理应用';
    els.footerKeep.title = keep ? '任务结束后保留本次打开的应用（可在设置中修改）' : '任务结束后自动清理本次打开的应用（可在设置中修改）';
    els.footerVersion.textContent = 'v' + S.version;
    els.footerMode.hidden = S.mode !== 'mock';

    els.inputHintText.textContent = busy ? '执行中 · 新任务会加入队列，当前完成后自动执行' : 'Ctrl + Enter 发送';
    const use = els.inputHint ? els.inputHint.querySelector('use') : null;
    if (use) use.setAttribute('href', busy ? '#i-list' : '#i-keyboard');

    updateComposerState();
    updateVoiceButtons();
    updateTestButton();
    updateSaveButton();
    updateTimers();
  }

  function updateComposerState() {
    const value = els.input.value;
    const empty = value.trim().length === 0;
    const loading = S.submitting;
    els.btnSubmit.classList.toggle('is-empty', empty);
    els.btnSubmit.classList.toggle('is-loading', loading);
    els.btnSubmit.disabled = loading || empty || !S.booted;
    els.submitLabel.textContent = loading ? '提交中…' : '交给落子';
    els.btnSubmit.title = empty ? '先写一句想让落子做的事（Ctrl + Enter）' : '提交任务（Ctrl + Enter）';
  }
  function updateVoiceButtons() {
    if (!els.btnVoice) return;
    const pending = S.voicePending;
    els.btnVoice.classList.toggle('is-loading', pending);
    els.btnVoice.disabled = pending || !S.booted;
    els.voiceLabel.textContent = pending ? '启动中…' : '语音';
    if (els.btnVoiceSettings) {
      els.btnVoiceSettings.classList.toggle('is-loading', pending);
      els.btnVoiceSettings.disabled = pending || !S.booted;
      els.voiceSettingsLabel.textContent = pending ? '启动中…' : '启动语音前厅';
    }
  }
  function updateTestButton() {
    if (!els.btnTestApi) return;
    els.btnTestApi.classList.toggle('is-loading', S.testPending);
    els.btnTestApi.disabled = S.testPending || !S.booted;
    els.testLabel.textContent = S.testPending ? '测试中…' : '测试连接';
  }
  function updateSaveButton() {
    if (!els.btnSave) return;
    els.btnSave.classList.toggle('is-loading', S.saving);
    els.btnSave.disabled = S.saving || !S.booted;
    els.saveLabel.textContent = S.saving ? '保存中…' : '保存设置';
  }
  function updateTimers() {
    const nodes = $$('[data-timer]', els.feed || document);
    for (let i = 0; i < nodes.length; i++) {
      const node = nodes[i];
      const card = cardById(node.getAttribute('data-timer'));
      if (!card) continue;
      node.textContent = fmtClock(now() - (card.startedAt || now()));
    }
  }

  /* ── Settings form ────────────────────────────────────────────────────── */
  function resetDraftFromSaved() {
    F.model = S.settings.model;
    F.base_url = S.settings.base_url || '';
    F.keep_apps_open = !!S.settings.keep_apps_open;
    F.max_steps = clampInt(S.settings.max_steps, 4, 12, 8);
    F.apiKey = '';
    F.clearKey = false;
    F.showKey = false;
  }
  function modelOptionList() {
    const list = (Array.isArray(S.allowedModels) && S.allowedModels.length ? S.allowedModels : Object.keys(MODEL_META)).slice();
    if (F.model && list.indexOf(F.model) < 0) list.push(F.model);
    if (S.settings.model && list.indexOf(S.settings.model) < 0) list.push(S.settings.model);
    return list;
  }
  function syncModelHint() {
    const meta = MODEL_META[F.model] || { badge: '可选', hint: '使用自定义 Planner 模型；请确认后端支持该模型。' };
    els.modelBadge.textContent = meta.badge;
    els.modelHint.textContent = meta.hint;
  }
  function normalizeBaseUrl(value) {
    return String(value == null ? '' : value).trim().replace(/\/+$/, '');
  }
  function isDirty() {
    if (String(F.apiKey || '').trim()) return true;
    if (F.clearKey) return true;
    if (F.model !== S.settings.model) return true;
    if (normalizeBaseUrl(F.base_url) !== normalizeBaseUrl(S.settings.base_url)) return true;
    if (!!F.keep_apps_open !== !!S.settings.keep_apps_open) return true;
    if (Number(F.max_steps) !== Number(S.settings.max_steps)) return true;
    return false;
  }
  function updateDirtyUI() {
    const dirty = isDirty();
    els.dirtyHint.hidden = !dirty;
    els.btnSave.classList.toggle('is-dirty', dirty);
  }
  function updateKeyUI() {
    const typed = !!String(F.apiKey || '').trim();
    els.apiKeyInput.type = F.showKey ? 'text' : 'password';
    els.apiKeyInput.value = F.apiKey || '';
    els.btnToggleKey.setAttribute('aria-pressed', F.showKey ? 'true' : 'false');
    els.btnToggleKey.title = F.showKey ? '隐藏 API Key' : '显示 / 隐藏 API Key';
    const eyeUse = els.eyeIco ? els.eyeIco.querySelector('use') : null;
    if (eyeUse) eyeUse.setAttribute('href', F.showKey ? '#i-eye-off' : '#i-eye');

    let state = 'empty';
    let stateText = '未配置';
    let placeholder = '尚未配置 · 粘贴你的 API Key';
    let hint = 'Key 仅保存在本机 Windows 凭据管理器，不会以明文显示，也不会写入日志。';
    if (F.clearKey) {
      state = 'pending-clear'; stateText = '保存后清除';
      placeholder = '保存后将清除已配置的 Key';
      hint = '保存后将清除本机保存的 Key；保存前可随时点击「撤销清除」。';
    } else if (typed) {
      state = 'new'; stateText = '保存后更新';
      placeholder = S.hasKey ? '已配置（留空不修改）' : '粘贴你的 API Key';
      hint = '保存后生效；Key 仅保存在本机 Windows 凭据管理器，不会以明文显示，也不会写入日志。';
    } else if (S.hasKey) {
      state = 'ok'; stateText = '已配置';
      placeholder = '已配置（留空不修改）';
    }
    els.keyState.dataset.state = state;
    els.keyStateText.textContent = stateText;
    els.apiKeyInput.placeholder = placeholder;
    els.keyHint.textContent = hint;

    if (F.clearKey) {
      els.btnClearKey.textContent = '撤销清除';
      els.btnClearKey.disabled = false;
      els.btnClearKey.title = '撤销清除，保留已配置的 Key';
    } else if (S.hasKey) {
      els.btnClearKey.textContent = '清除 Key';
      els.btnClearKey.disabled = false;
      els.btnClearKey.title = '保存后清除已配置的 API Key';
    } else {
      els.btnClearKey.textContent = '清除 Key';
      els.btnClearKey.disabled = !typed;
      els.btnClearKey.title = typed ? '清空输入框中的 Key' : '当前没有可清除的 Key';
    }
  }
  function syncStepsUI() {
    const v = clampInt(F.max_steps, 4, 12, 8);
    F.max_steps = v;
    els.maxStepsRange.value = String(v);
    els.maxStepsRange.style.setProperty('--pct', (((v - 4) / 8) * 100).toFixed(1) + '%');
    els.maxStepsVal.textContent = v + ' 步';
    els.btnStepsMinus.disabled = v <= 4;
    els.btnStepsPlus.disabled = v >= 12;
  }
  function syncKeepUI() {
    els.keepAppsToggle.setAttribute('aria-checked', F.keep_apps_open ? 'true' : 'false');
    els.keepAppsDesc.textContent = F.keep_apps_open
      ? '不自动关闭计算器、浏览器等本次打开的应用'
      : '任务结束后自动关闭本次打开的应用';
  }
  function syncFormUI() {
    // model options (ensure current option exists)
    const list = modelOptionList();
    els.modelSelect.innerHTML = list.map((m) => '<option value="' + esc(m) + '">' + esc((MODEL_META[m] && MODEL_META[m].option) || m) + '</option>').join('');
    if (list.indexOf(F.model) < 0) F.model = list[0];
    els.modelSelect.value = F.model;
    syncModelHint();
    els.baseUrlInput.value = F.base_url || '';
    syncKeepUI();
    syncStepsUI();
    updateKeyUI();
    updateDirtyUI();
  }

  function hideFormAlert() {
    if (!els.formAlert) return;
    els.formAlert.hidden = true;
    els.formAlertText.textContent = '';
  }
  function showFormAlert(message) {
    if (!els.formAlert) return;
    els.formAlertText.textContent = String(message || '操作失败');
    els.formAlert.hidden = false;
    try { els.setScroll.scrollTo({ top: 0, behavior: prefersReduced() ? 'auto' : 'smooth' }); } catch (e) { /* ignore */ }
  }

  function renderTestResult() {
    const box = els.testResult;
    if (!box) return;
    const r = S.testResult;
    if (!r) {
      box.hidden = true;
      box.innerHTML = '';
      box.removeAttribute('data-state');
      return;
    }
    const pending = !!r.pending;
    const state = pending ? 'pending' : (r.ok ? 'ok' : 'fail');
    box.hidden = false;
    box.dataset.state = state;
    const icoHtml = pending ? '<span class="state-spinner" aria-hidden="true"></span>' : icon(r.ok ? 'check' : 'alert-triangle');
    const ms = r.latency != null ? Math.round(Number(r.latency)) + ' ms' : (pending ? '' : (r.wall != null ? r.wall + ' ms' : ''));
    let html = '<span class="test-result__ico" aria-hidden="true">' + icoHtml + '</span>';
    html += '<span class="test-result__body"><span class="test-result__title">' + esc(r.title || (r.ok ? '连接正常' : '连接失败')) + '</span>';
    if (r.message) html += '<span class="test-result__msg">' + esc(r.message) + '</span>';
    if (r.dirty) html += '<span class="test-result__note">' + icon('info') + ' 表单有未保存的修改，本次测试使用的是已保存的配置。</span>';
    html += '</span>';
    if (ms) html += '<span class="test-result__ms" title="接口往返延迟">' + esc(ms) + '</span>';
    box.innerHTML = html;
  }

  async function testConnection() {
    if (S.testPending || !S.booted) return;
    S.testPending = true;
    const wasDirty = isDirty();
    S.testResult = { pending: true, title: '正在测试连接…', message: '使用已保存的配置与 Key 访问模型接口', dirty: wasDirty };
    updateTestButton();
    renderTestResult();
    let res = null;
    const t0 = performance.now();
    try {
      res = await withTimeout(apiCall('test_api'), 26000, '测试超时（26 秒），请检查网络或 Base URL');
    } catch (err) {
      res = { ok: false, message: '测试失败：' + errText(err), latency_ms: null };
    }
    const wall = Math.round(performance.now() - t0);
    const ok = !!(res && res.ok === true);
    const latency = res && res.latency_ms != null && Number.isFinite(Number(res.latency_ms)) ? Number(res.latency_ms) : null;
    const message = res && (res.message || res.error) ? String(res.message || res.error) : (ok ? '接口可用' : '未能连接到接口，请检查网络、Base URL 与 API Key');
    S.testResult = {
      ok: ok,
      title: ok ? '连接正常' : '连接失败',
      message: message,
      latency: latency,
      wall: wall,
      dirty: wasDirty || isDirty(),
      at: now()
    };
    S.testPending = false;
    updateTestButton();
    renderTestResult();
    if (els.testResult && els.testResult.scrollIntoView) {
      try { els.testResult.scrollIntoView({ block: 'nearest', behavior: prefersReduced() ? 'auto' : 'smooth' }); } catch (e) { /* ignore */ }
    }
  }

  async function saveSettings() {
    if (S.saving || !S.booted) return;
    hideFormAlert();
    const payload = {
      model: F.model,
      base_url: normalizeBaseUrl(F.base_url),
      keep_apps_open: !!F.keep_apps_open,
      max_steps: clampInt(F.max_steps, 4, 12, 8)
    };
    const key = String(F.apiKey || '').trim();
    const wasClear = !!F.clearKey;
    if (key) payload.api_key = key;
    else if (wasClear) payload.clear_api_key = true;

    if (payload.base_url && !/^https?:\/\//i.test(payload.base_url)) {
      openAdvanced();
      showFormAlert('Base URL 必须以 http:// 或 https:// 开头');
      try { els.baseUrlInput.focus(); } catch (e) { /* ignore */ }
      return;
    }
    if (key && (key.length < 8 || /\s/.test(key))) {
      showFormAlert('API Key 格式看起来不正确：至少 8 位，且不能包含空格');
      try { els.apiKeyInput.focus(); } catch (e) { /* ignore */ }
      return;
    }
    if (key && wasClear) { /* new key supersedes clear */ delete payload.clear_api_key; }

    S.saving = true;
    updateSaveButton();
    let res = null;
    try {
      res = await withTimeout(apiCall('save_settings', payload), 16000, '保存超时，请重试');
    } catch (err) {
      S.saving = false;
      updateSaveButton();
      showFormAlert('保存失败：' + errText(err));
      toast('保存失败：' + errText(err), 'error', 5000);
      return;
    }
    S.saving = false;
    updateSaveButton();

    if (!res || res.ok !== true) {
      const msg = (res && (res.error || res.message)) || '保存失败，请稍后重试';
      if (res && typeof res.has_api_key === 'boolean') S.hasKey = res.has_api_key;
      if (res && res.settings && typeof res.settings === 'object') S.settings = normalizeSettings(res.settings);
      updateKeyUI();
      updateDirtyUI();
      renderChrome();
      showFormAlert(msg);
      toast('保存失败：' + msg, 'error', 5200);
      return;
    }

    // Success: adopt backend-normalised settings.
    const saved = res.settings && typeof res.settings === 'object' ? normalizeSettings(res.settings) : normalizeSettings(payload);
    S.settings = saved;
    if (typeof res.has_api_key === 'boolean') S.hasKey = res.has_api_key;
    else {
      if (key) S.hasKey = true;
      if (wasClear) S.hasKey = false;
    }
    resetDraftFromSaved();
    syncFormUI();
    hideFormAlert();
    renderChrome();
    renderFeed({ preserve: true });
    toast('已保存', 'success', 2600);
    announce('设置已保存');
  }

  function resetDefaults() {
    if (S.saving) return;
    const list = modelOptionList();
    F.model = list.indexOf('qwen3.8-flash') >= 0 ? 'qwen3.8-flash' : (list[0] || DEFAULT_SETTINGS.model);
    F.base_url = '';
    F.keep_apps_open = true;
    F.max_steps = 8;
    F.apiKey = '';
    F.clearKey = false;
    F.showKey = false;
    hideFormAlert();
    syncFormUI();
    toast('已填入默认值，点击「保存设置」后生效', 'info', 3200);
  }
  function openAdvanced() {
    if (els.advancedBase && !els.advancedBase.open) els.advancedBase.open = true;
  }
  function handleFormChanged() {
    hideFormAlert();
    updateDirtyUI();
  }

  /* ── Settings view ────────────────────────────────────────────────────── */
  function focusables(root) {
    return $$('button, [href], input, select, textarea, summary, [tabindex]:not([tabindex="-1"])', root).filter((node) => {
      if (node.disabled) return false;
      if (node.hidden) return false;
      if (node.closest('[hidden]')) return false;
      return node.getClientRects().length > 0;
    });
  }
  function openSettings() {
    if (S.view === 'settings') return;
    S.userTouched = true;
    S.view = 'settings';
    els.userTouched = true;
    hideFormAlert();
    syncFormUI();
    renderTestResult();
    els.app.dataset.view = 'settings';
    els.btnSettings.classList.add('is-active');
    els.btnSettings.setAttribute('aria-expanded', 'true');
    els.viewHome.setAttribute('aria-hidden', 'true');
    els.viewHome.inert = true;
    els.viewSettings.removeAttribute('aria-hidden');
    els.viewSettings.inert = false;
    setTimeout(() => {
      if (S.view === 'settings') {
        try {
          // Focus the scroll region (tabindex=-1) rather than a button so no focus ring
          // is painted by default; Tab then enters the form at the first field.
          (els.setScroll || els.btnBack).focus({ preventScroll: true });
        } catch (e) { /* ignore */ }
      }
    }, 80);
  }
  function closeSettings() {
    if (S.view !== 'settings') return;
    S.view = 'home';
    els.app.dataset.view = 'home';
    els.btnSettings.classList.remove('is-active');
    els.btnSettings.setAttribute('aria-expanded', 'false');
    els.viewSettings.setAttribute('aria-hidden', 'true');
    els.viewSettings.inert = true;
    els.viewHome.removeAttribute('aria-hidden');
    els.viewHome.inert = false;
    clearArmedQuit();
    setTimeout(() => {
      if (S.view === 'home') {
        try { els.btnSettings.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
      }
    }, 80);
  }

  function trapTab(e) {
    if (e.key !== 'Tab') return;
    const nodes = focusables(els.viewSettings);
    if (!nodes.length) return;
    const first = nodes[0];
    const last = nodes[nodes.length - 1];
    const active = document.activeElement;
    if (e.shiftKey) {
      if (active === first || !els.viewSettings.contains(active)) { e.preventDefault(); last.focus(); }
    } else if (active === last) {
      e.preventDefault(); first.focus();
    }
  }

  function clearArmedQuit() {
    S.quitArmed = false;
    if (S.quitTimer) { clearTimeout(S.quitTimer); S.quitTimer = null; }
    if (els.quitLabel) els.quitLabel.textContent = '退出落子';
    if (els.btnQuit) els.btnQuit.classList.remove('is-armed');
  }

  /* ── Feed actions ─────────────────────────────────────────────────────── */
  async function copyText(text) {
    const value = String(text == null ? '' : text);
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(value);
        return true;
      }
    } catch (e) { /* fall through to legacy path */ }
    try {
      const ta = document.createElement('textarea');
      ta.value = value;
      ta.setAttribute('readonly', 'readonly');
      ta.style.position = 'fixed';
      ta.style.left = '-9999px';
      ta.style.top = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return !!ok;
    } catch (e) {
      return false;
    }
  }
  async function copyAnswer(card) {
    const ok = await copyText(card.answer);
    if (!ok) { toast('复制失败，请手动选择文字复制', 'warn', 3200); return; }
    S.copyCardId = card.id;
    if (S.copyTimer) clearTimeout(S.copyTimer);
    S.copyTimer = setTimeout(() => {
      S.copyCardId = null;
      S.copyTimer = null;
      if (els.feed && S.tasks.some((c) => c.id === card.id)) renderFeed({ preserve: true });
    }, 1700);
    renderFeed({ preserve: true });
    announce('已复制答复');
  }

  async function clearHistory(btn) {
    if (S.clearing) return;
    S.clearing = true;
    if (btn) btn.disabled = true;
    try {
      if (hasApi('clear_history')) {
        const res = await withTimeout(apiCall('clear_history'), 6000, '清空历史超时');
        if (res && res.ok === false) throw new Error(res.error || res.message || '清空失败');
      }
      S.clear = { mark: S.cursor, ts: now() / 1000 };
      saveClear(S.clear);
      S.tasks = S.tasks.filter((c) => !isDone(c));
      S.openSteps = {};
      S.answerOverflow = {};
      S.copyCardId = null;
      S.clearing = false;
      S.follow = true;
      S.smoothScroll = false;
      renderFeed({ preserve: false });
      renderQueue();
      renderChrome();
      toast('已清空历史记录', 'success', 2600);
      announce('已清空历史记录');
    } catch (err) {
      S.clearing = false;
      renderFeed({ preserve: true });
      renderQueue();
      renderChrome();
      toast('清空失败：' + errText(err), 'error', 4400);
    }
  }

  /* ── Submit / poll lifecycle ──────────────────────────────────────────── */
  function nudgeEmpty() {
    const composer = els.composer;
    if (composer) {
      composer.classList.remove('is-shake');
      void composer.offsetWidth;
      composer.classList.add('is-shake');
      setTimeout(() => composer.classList.remove('is-shake'), 450);
    }
    toast('先写一句想让落子做的事吧', 'info', 2300);
    try { els.input.focus(); } catch (e) { /* ignore */ }
  }

  async function submitTask(raw, opts) {
    opts = opts || {};
    const text = String(raw == null ? '' : raw).trim();
    if (!text) { if (!opts.auto) nudgeEmpty(); return false; }
    if (S.submitting || !S.booted) return false;
    if (opts.auto) {
      if (S.userTouched || S.view !== 'home') return false;
    }
    S.submitting = true;
    updateComposerState();
    let res = null;
    try {
      res = await withTimeout(apiCall('run_task', text), 14000, '提交任务超时，请稍后重试');
    } catch (err) {
      S.submitting = false;
      updateComposerState();
      toast('提交失败：' + errText(err), 'error', 5200);
      return false;
    }
    S.submitting = false;
    if (!res || res.ok === false) {
      updateComposerState();
      toast((res && (res.message || res.error)) || '任务提交失败，请稍后重试', 'error', 4800);
      return false;
    }
    S.lastSubmitAt = now();
    if (!opts.keepInput) {
      els.input.value = '';
      saveDraftNow('');
      autoGrowInput();
      updateCharCount();
    }
    updateComposerState();

    if (res.queued) {
      const rawPos = Number(res.position);
      const pos = Number.isFinite(rawPos) && rawPos > 0 ? rawPos : S.queue.length + 1;
      if (S.queue.indexOf(text) < 0) S.queue.splice(Math.min(pos - 1, S.queue.length), 0, text);
      renderQueue();
      renderChrome();
      if (!opts.auto) {
        toast('已排队，当前完成后自动执行', 'queue', 3600, { detail: text });
        announce('已排队，当前完成后自动执行');
      }
    } else {
      let card = null;
      for (let i = 0; i < S.tasks.length; i++) {
        if (S.tasks[i].state === 'awaiting' && S.tasks[i].task === text) { card = S.tasks[i]; break; }
      }
      if (!card) card = newCard(text, 'awaiting');
      S.newCardId = card.id;
      S.follow = true;
      S.smoothScroll = false;
      renderFeed({ preserve: false });
      renderChrome();
      if (!opts.auto) announce('已提交任务：' + truncate(text, 40));
    }
    if (!opts.auto) {
      setTimeout(() => {
        try { if (S.view === 'home' && S.booted) els.input.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
      }, 40);
    }
    return true;
  }

  function registerPollFailure(err) {
    S.pollFailures += 1;
    if (S.pollFailures >= 3 && !S.offline) {
      S.offline = true;
      if (S.booted) {
        renderFeed({ preserve: true });
        refreshVoiceUI();
      }
    }
    S.lastPollError = errText(err);
  }
  function handlePollPayload(res, startedAt) {
    const p = normalizePoll(res);
    const beforeQueue = queueKey();
    const flags = { cards: false, queue: false, answerInfo: null, errorMsg: null, cleanup: null, chrome: false, voice: false, voiceAnswer: null, voiceError: null, voiceExit: false };
    let recovered = false;
    if (S.offline) {
      S.offline = false;
      S.pollFailures = 0;
      flags.chrome = true;
      recovered = true;
      renderFeed({ preserve: true });
      toast('已重新连接到本地服务', 'success', 2600);
    }
    S.pollFailures = 0;
    for (let i = 0; i < p.events.length; i++) handleEvent(p.events[i], flags, false);
    S.cursor = Math.max(S.cursor, p.next);
    let reconciled = false;
    if (p.status) {
      applyStatus(p.status, { fromPollStartedAt: startedAt });
      if (p.status.running && p.status.current_task && !findActiveCard() && !S.tasks.some((c) => isDone(c) && c.task === p.status.current_task && p.events.some((e) => e.type === 'answer'))) {
        // Very defensive: a `start` was missed (trimmed bus) — show the running task anyway.
        const card = newCard(String(p.status.current_task), 'running');
        card.startedAt = now();
        flags.cards = true;
        reconciled = true;
      }
    }
    if (queueKey() !== beforeQueue) flags.queue = true;
    if (flags.cards) {
      renderFeed({ preserve: true });
    } else if (reconciled) {
      renderFeed({ preserve: true });
    }
    if (flags.queue) renderQueue();
    if (flags.cards || flags.queue || flags.chrome) renderChrome();
    if (flags.answerInfo) {
      const a = flags.answerInfo;
      const shortTask = truncate(a.task, 18);
      if (a.success) {
        announce('任务完成：' + shortTask);
        if (S.view !== 'home') toast('任务已完成 · ' + shortTask, 'success', 3200);
      } else if (a.needUser) {
        announce('落子需要你补充信息');
        toast('落子想确认一下：' + shortTask, 'warn', 3600);
      } else {
        announce('任务未能完成：' + shortTask);
        const why = a.error ? truncate(a.error, 46) : '详情见任务记录';
        toast('任务未能完成 · ' + why, 'error', 4800);
      }
    }
    if (flags.errorMsg) toast('落子遇到问题：' + truncate(flags.errorMsg, 80), 'error', 4800);

    // ── voice_* events (v2.1) ──────────────────────────────────────────
    if (flags.voice || flags.voiceAnswer || flags.voiceError || flags.voiceExit || recovered) {
      refreshVoiceUI();
    }
    if (flags.voiceAnswer) {
      const a = flags.voiceAnswer;
      const shortTask = truncate(a.task, 16);
      announce('语音任务完成：' + shortTask);
      if (a.success) {
        if (!S.compact) toast('语音任务完成 · ' + shortTask, 'success', 3000);
      } else if (a.needUser) {
        toast('语音任务需要补充 · ' + shortTask, 'warn', 3600);
      } else {
        announce('语音任务未能完成：' + shortTask);
        toast('语音任务未能完成 · ' + truncate(a.error || '详情见语音卡片', 44), 'error', 4800);
      }
    }
    if (flags.voiceError) toast('语音前厅出错：' + truncate(flags.voiceError, 70), 'error', 5000);
    if (flags.voiceExit) toast('语音前厅已停止', 'info', 2800);
  }

  async function pollOnce() {
    if (S.polling || !S.booted) return;
    S.polling = true;
    const startedAt = now();
    S.pollStartedAt = startedAt;
    let res = null;
    try {
      res = await withTimeout(apiCall('poll_events', S.cursor), 6000, 'poll_events 超时');
      if (!res || res.ok === false) throw new Error((res && (res.error || res.message)) || 'poll_events 失败');
    } catch (err) {
      S.polling = false;
      registerPollFailure(err);
      return;
    }
    S.polling = false;
    try {
      handlePollPayload(res, startedAt);
    } catch (err) {
      // Rendering errors must never break event polling.
      registerPollFailure(err);
    }
  }

  function schedulePoll() {
    if (S.pollTimer) clearTimeout(S.pollTimer);
    const delay = S.offline ? OFFLINE_POLL_MS : POLL_MS;
    S.pollTimer = setTimeout(pollTick, delay);
  }
  async function pollTick() {
    S.pollTimer = null;
    if (!S.booted) return;
    await pollOnce();
    if (S.booted) schedulePoll();
  }
  async function retryPollNow() {
    await pollOnce();
    schedulePoll();
  }

  async function initialPoll() {
    let payload = null;
    try {
      const res = await withTimeout(apiCall('poll_events', 0), 7000, 'poll_events 超时');
      if (res && res.ok !== false) payload = res;
    } catch (e) {
      payload = null;
    }
    if (payload) {
      const p = normalizePoll(payload);
      const flags = { cards: false, queue: false };
      for (let i = 0; i < p.events.length; i++) handleEvent(p.events[i], flags, true);
      S.cursor = Math.max(S.cursor, p.next);
      if (p.status) {
        applyStatus(p.status, { fromInitial: true });
        if (p.status.running && p.status.current_task && !findActiveCard()) {
          const card = newCard(String(p.status.current_task), 'running');
          card.startedAt = now();
        }
      }
      mergeBootHistory();
    } else {
      hydrateFromBootstrap();
    }
    S.newCardId = null;
    S.newStepKey = null;
    S.follow = true;
    S.smoothScroll = false;
  }

  /* ── Voice ────────────────────────────────────────────────────────────── */
  function showVoiceNotice(text) {
    if (els.voiceNoticeTimer) clearTimeout(els.voiceNoticeTimer);
    els.voiceNoticeText.textContent = text;
    els.voiceNotice.hidden = false;
    els.voiceNoticeTimer = setTimeout(() => { hideVoiceNotice(); }, 9000);
  }
  function hideVoiceNotice() {
    if (els.voiceNoticeTimer) { clearTimeout(els.voiceNoticeTimer); els.voiceNoticeTimer = null; }
    if (els.voiceNotice) els.voiceNotice.hidden = true;
  }
  function showVoiceStatus(state, text) {
    if (!els.voiceStatus) return;
    els.voiceStatus.hidden = false;
    els.voiceStatus.dataset.state = state === 'fail' ? 'fail' : 'ok';
    els.voiceStatus.innerHTML = icon(state === 'fail' ? 'alert-circle' : 'wave') + '<span>' + esc(text) + '</span>';
  }
  function clearVoiceStatus() {
    if (!els.voiceStatus) return;
    els.voiceStatus.hidden = true;
    els.voiceStatus.innerHTML = '';
  }
  /* ── Voice UI: status, full-window strip, compact voice mini window ───── */
  function voiceStatusInfo() {
    const v = S.voice;
    if (S.offline) return { state: 'offline', text: '连接中断 · 重试中' };
    const q = v.queued.length;
    if (v.running) {
      if (v.state === 'executing') return { state: 'executing', text: q ? ('正在执行 · 排队 ' + q) : '正在执行…' };
      if (v.state === 'connecting') return { state: 'connecting', text: q ? ('正在连接 · 排队 ' + q) : '正在连接…' };
      if (v.state === 'error') return { state: 'error', text: '语音出错' };
      if (v.state === 'idle') return { state: 'idle', text: q ? ('语音待机 · 排队 ' + q) : '语音待机' };
      return { state: 'listening', text: q ? ('正在听 · 排队 ' + q) : '正在听…' };
    }
    if (v.state === 'error') return { state: 'error', text: '语音出错' };
    if (v.state === 'exited' || voiceHasRecords()) return { state: 'exited', text: '语音已停止' };
    return { state: 'idle', text: '语音待命' };
  }
  function waveHtml(count) {
    let h = '<span class="wave" aria-hidden="true">';
    for (let i = 0; i < (count || 5); i++) h += '<i></i>';
    return h + '</span>';
  }
  function voiceToolLabel(tool) {
    return TOOL_META[tool] || { label: tool || '步骤', icon: 'terminal' };
  }
  function voiceCardMeta(card) {
    const parts = [];
    const n = Math.max(card.stepsCount == null ? 0 : card.stepsCount, card.steps.length);
    if (n > 0) parts.push(n + ' 步');
    if (card.elapsed != null && !(card.elapsed === 0 && card.state === 'ask')) parts.push(fmtDur(card.elapsed));
    return parts.join(' · ') || '刚刚完成';
  }
  function flattenMd(text) {
    return String(text == null ? '' : text).replace(/\*\*|__|`/g, '').replace(/\s+/g, ' ').trim();
  }

  function compactEmptyHtml() {
    return '<div class="cv-empty" role="status">' +
      '<span class="cv-empty__orb" aria-hidden="true">' + icon('wave') + '</span>' +
      '<span class="cv-empty__title">点击语音，说话即可</span>' +
      '<span class="cv-empty__sub">识别语言文字会实时出现在这里 · 支持中文自动识别</span>' +
    '</div>';
  }

  function compactQueueHtml() {
    const q = S.voice.queued;
    if (!q.length) return '';
    const text = q.map((x) => x.task).join('  ·  ');
    return '<div class="cv__queue" aria-label="语音任务排队">' + icon('list') + '<b>待执行 ' + q.length + '</b><span title="' + esc(text) + '">' + esc(text) + '</span></div>';
  }

  function compactAnswerHtml() {
    const card = voiceLatestCard();
    if (!card) return '';
    if (card.state === 'running' || card.state === 'awaiting') {
      const lastStep = card.steps.length ? card.steps[card.steps.length - 1] : null;
      let stepHtml;
      if (lastStep) {
        const meta = voiceToolLabel(lastStep.tool);
        stepHtml = '<div class="cv-ans__step">' + icon(meta.icon) + '<span><b>' + esc(meta.label) + '</b> · ' + esc(truncate(lastStep.summary || '', 72)) + '</span></div>';
      } else {
        stepHtml = '<div class="cv-ans__step cv-ans__step--thinking"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span><span>落子正在理解任务…</span></div>';
      }
      return '<section class="cv-ans cv-ans--running" aria-label="正在执行的语音任务">' +
        '<div class="cv-ans__head"><span class="state-badge state-badge--running"><span class="state-spinner" aria-hidden="true"></span><span>执行中</span></span><span class="cv-ans__kind">' + icon('mic') + '语音任务</span><span class="cv-ans__meta">' + (card.steps.length ? card.steps.length + ' 步' : '刚刚开始') + '</span></div>' +
        '<div class="cv-ans__task" title="' + esc(card.task) + '">' + esc(card.task) + '</div>' +
        stepHtml +
      '</section>';
    }
    const fail = card.state === 'fail';
    const ask = card.state === 'ask';
    const cls = fail ? ' cv-ans--fail' : ask ? ' cv-ans--ask' : '';
    const raw = card.answer || '';
    const hasBody = !!raw.trim();
    const copied = S.copyVoiceId === card.id;
    const badgeMap = {
      done: { cls: 'done', ico: 'check', text: '已完成' },
      fail: { cls: 'fail', ico: 'alert-triangle', text: '未能完成' },
      ask: { cls: 'ask', ico: 'help', text: '需要补充' }
    };
    const b = badgeMap[card.state] || badgeMap.done;
    let h = '<section class="cv-ans' + cls + '" aria-label="语音任务答案">';
    h += '<div class="cv-ans__head"><span class="state-badge state-badge--' + b.cls + '">' + icon(b.ico) + '<span>' + b.text + '</span></span><span class="cv-ans__kind">' + icon('mic') + '语音任务</span><span class="cv-ans__meta">' + esc(voiceCardMeta(card)) + '</span>';
    if (hasBody) h += '<button class="cv-ans__copy' + (copied ? ' is-done' : '') + '" type="button" data-caction="copy-voice" data-vid="' + card.id + '" title="' + (copied ? '已复制' : '复制答复') + '" aria-label="复制答复">' + icon(copied ? 'check' : 'copy') + '</button>';
    h += '</div>';
    h += '<div class="cv-ans__task" title="' + esc(card.task) + '">' + esc(card.task) + '</div>';
    if (hasBody) {
      h += '<div class="answer__body cv-ans__body" data-vbody="' + card.id + '">' + richText(raw) + '</div>';
      h += '<button class="answer__more cv-ans__more" type="button" data-caction="toggle-voice-answer" data-vid="' + card.id + '" aria-expanded="' + (card.answerOpen ? 'true' : 'false') + '" hidden>' + icon('chevron-down') + '<span>' + (card.answerOpen ? '收起' : '展开全文') + '</span></button>';
    } else if (!card.error) {
      h += '<div class="answer__body cv-ans__body">' + richText(fail ? '任务没有完成，但落子没有留下更多说明。' : '任务已完成。') + '</div>';
    }
    if (card.error) h += '<div class="answer__error cv-ans__error">' + icon('alert-circle') + '<span>' + esc(card.error) + '</span></div>';
    if (ask && !card.error) h += '<div class="answer__hint cv-ans__hint">' + icon('info') + '<span>补充信息后，重新提交任务即可继续。</span></div>';
    h += '</section>';
    return h;
  }

  function compactContentHtml() {
    const v = S.voice;
    const partial = v.partial || '';
    const final = v.lastFinal || '';
    const trulyEmpty = !partial && !final && !v.tasks.length && !v.queued.length && !v.running && v.state !== 'error';
    let h = '';
    if (trulyEmpty) return compactEmptyHtml();

    let tstate = 'listen';
    let speech = '';
    if (partial) {
      tstate = 'partial';
      speech = '<div class="cv__speech"><p class="cv__speech-text">' + esc(partial) + '<span class="cv__caret" aria-hidden="true"></span></p></div>';
    } else if (v.speechActive) {
      tstate = 'listen';
      speech = '<div class="cv__listen">' + waveHtml(5) + '<span class="cv__listen-text">正在听，请说话…</span></div>';
    } else if (final) {
      tstate = 'final';
      const tag = v.lastFinalQueued ? 'queued' : (v.lastFinalExecuting && v.running ? 'executing' : 'done');
      const tagText = tag === 'queued' ? '已排队' : tag === 'executing' ? '执行中' : (v.lastFinalIgnored ? '未执行' : '已识别');
      speech = '<div class="cv__speech"><p class="cv__speech-text">' + esc(final) + '</p><span class="cv__final-tag" data-tag="' + tag + '">' + icon(tag === 'queued' ? 'clock' : 'check') + tagText + '</span></div>';
    } else {
      let hint;
      if (v.state === 'error') hint = v.message || '语音前厅出错，可点「启动语音」重试';
      else if (v.state === 'connecting') hint = v.message || '正在连接语音前厅…';
      else if (v.state === 'executing') hint = '正在执行语音任务，可以继续说话排队…';
      else if (v.running) hint = v.message || '正在听，请说话…';
      else if (v.queued.length) hint = '等待执行语音任务…';
      else hint = v.message || '正在听，请说话…';
      speech = '<div class="cv__listen">' + ((v.running || v.queued.length) ? waveHtml(5) : icon('wave')) + '<span class="cv__listen-text">' + esc(hint) + '</span></div>';
    }
    let lastHtml = '';
    if ((partial || v.speechActive) && final) {
      lastHtml = '<div class="cv__last">' + icon('check') + '<span>上一句</span><b title="' + esc(final) + '">' + esc(final) + '</b></div>';
    }
    h += '<div class="cv__transcript" data-state="' + tstate + '" role="status" aria-live="polite">' + speech + lastHtml + '</div>';
    if (v.state === 'error' && v.message) {
      h += '<div class="cv__notice" data-state="error" role="alert">' + icon('alert-circle') + '<span>语音前厅出错：' + esc(v.message) + '。可以点「启动语音」重试，或在语音窗口查看详情。</span></div>';
    }
    h += compactAnswerHtml();
    h += compactQueueHtml();
    return h;
  }

  function hydrateCompactClamp() {
    const bodies = $$('.cv-ans__body[data-vbody]', els.cInner || document);
    for (let i = 0; i < bodies.length; i++) {
      const body = bodies[i];
      const id = body.getAttribute('data-vbody');
      const card = S.voice.tasks.find((c) => c.id === id);
      if (!card) continue;
      const ansEl = body.parentElement;
      const more = ansEl ? ansEl.querySelector('.cv-ans__more') : null;
      body.classList.remove('is-clamped');
      const full = body.scrollHeight;
      const overflow = full > 84;
      if (!more) continue;
      if (!overflow) { more.hidden = true; continue; }
      more.hidden = false;
      if (card.answerOpen) {
        body.classList.remove('is-clamped');
        more.setAttribute('aria-expanded', 'true');
        const sp = more.querySelector('span'); if (sp) sp.textContent = '收起';
      } else {
        body.classList.add('is-clamped');
        more.setAttribute('aria-expanded', 'false');
        const sp = more.querySelector('span'); if (sp) sp.textContent = '展开全文 · ' + String(card.answer || '').length + ' 字';
      }
    }
  }

  function updateCompactVoiceButton() {
    if (!els.cBtnVoice) return;
    const pending = S.voicePending;
    const running = S.voice.running;
    els.cBtnVoice.classList.toggle('is-loading', pending);
    els.cBtnVoice.classList.toggle('is-running', running && !pending);
    els.cBtnVoice.disabled = pending || !S.booted;
    els.cBtnVoice.setAttribute('aria-label', running ? '语音前厅运行中，点击查看状态' : '启动语音');
    els.cVoiceLabel.textContent = pending ? '启动中…' : (running ? '语音运行中' : '启动语音');
    els.cBtnVoice.title = running ? '语音前厅已在运行（独立窗口），按 Ctrl+C 停止' : '启动语音前厅（独立窗口）';
    const use = els.cVoiceIco ? els.cVoiceIco.querySelector('use') : null;
    if (use) use.setAttribute('href', running && !pending ? '#i-wave' : '#i-mic');
  }

  function renderCompact() {
    if (!els.cInner || !els.viewCompact) return;
    const v = S.voice;
    const sc = els.cScroll;
    const prevTop = sc ? sc.scrollTop : 0;
    const prevNearBottom = !sc || (sc.scrollHeight - sc.scrollTop - sc.clientHeight < 48);
    const info = voiceStatusInfo();
    if (els.cLangBadge) els.cLangBadge.textContent = v.language || DEFAULT_VOICE_LANGUAGE;
    if (els.cLangPill) els.cLangPill.title = '语音输入语言：' + (v.language || DEFAULT_VOICE_LANGUAGE);
    if (els.cOrb) els.cOrb.dataset.state = info.state;
    if (els.cStatus) {
      els.cStatus.dataset.state = info.state;
      els.cStatus.title = (v.state === 'error' && v.message) ? v.message : info.text;
    }
    if (els.cStatusText) els.cStatusText.textContent = info.text;
    els.cInner.innerHTML = compactContentHtml();
    hydrateCompactClamp();
    // Centre a lone transcript between the top row and the actions (listening / partial, no answer yet).
    els.cInner.classList.toggle('cv__inner--solo', !els.cInner.querySelector('.cv-ans, .cv__queue, .cv-empty') && !!els.cInner.querySelector('.cv__transcript'));
    const tr = els.cInner.querySelector('.cv__transcript');
    if (tr) tr.scrollTop = tr.scrollHeight;
    if (sc) {
      if (S.compactForceScroll || prevNearBottom) sc.scrollTop = sc.scrollHeight;
      else sc.scrollTop = Math.min(prevTop, Math.max(0, sc.scrollHeight - sc.clientHeight));
      S.compactForceScroll = false;
    }
    updateCompactVoiceButton();
    if (els.cHint) {
      let hint;
      if (v.running) hint = v.state === 'executing' ? '正在执行语音任务，继续说话会自动排队' : '直接说话即可 · 按 Ctrl+C 停止语音窗口';
      else if (voiceHasRecords()) hint = '语音已停止 · 点「启动语音」再次开启';
      else hint = '点左侧「启动语音」，说话即可';
      els.cHint.textContent = hint;
    }
  }

  function renderVoiceStrip() {
    const strip = els.voiceStrip;
    if (!strip || !els.app) return;
    const v = S.voice;
    const show = !S.compact && (v.running || voiceHasRecords() || (v.state === 'error' && !!v.message));
    els.app.dataset.voice = show ? 'on' : 'off';
    strip.hidden = !show;
    if (!show) return;
    const info = voiceStatusInfo();
    if (els.vsOrb) els.vsOrb.dataset.state = info.state;
    if (els.vsLang) els.vsLang.textContent = v.language || DEFAULT_VOICE_LANGUAGE;
    if (els.vsStatus) {
      els.vsStatus.dataset.state = info.state;
      els.vsStatus.title = (v.state === 'error' && v.message) ? v.message : info.text;
    }
    if (els.vsStatusText) els.vsStatusText.textContent = info.text;
    if (els.vsQueue) {
      els.vsQueue.hidden = v.queued.length === 0;
      els.vsQueue.textContent = v.queued.length ? '排队 ' + v.queued.length : '';
    }
    if (els.vsText) {
      if (v.partial) {
        els.vsText.innerHTML = waveHtml(4) + '<span class="vs__partial">' + esc(v.partial) + '</span><span class="vs__caret" aria-hidden="true"></span>';
      } else if (v.speechActive) {
        els.vsText.innerHTML = waveHtml(4) + '<span class="vs__placeholder">正在听，请说话…</span>';
      } else if (v.lastFinal) {
        els.vsText.innerHTML = icon('check') + '<span class="vs__final">' + esc(v.lastFinal) + '</span>';
      } else {
        const ph = v.running
          ? (v.state === 'executing' ? '正在执行语音任务，可以继续说话排队…' : (v.message || '正在听，请说话…'))
          : '点击语音，说话即可';
        els.vsText.innerHTML = '<span class="vs__placeholder">' + esc(ph) + '</span>';
      }
      els.vsText.title = v.partial || v.lastFinal || '';
    }
    if (els.vsAnswer) {
      const card = voiceLatestCard();
      let prev = null;
      if (card) {
        if (card.state === 'running' || card.state === 'awaiting') {
          const last = card.steps.length ? card.steps[card.steps.length - 1] : null;
          const meta = last ? voiceToolLabel(last.tool) : null;
          prev = { state: 'running', label: '正在执行', ico: 'sparkles', text: last ? (meta.label + ' · ' + (last.summary || '')) : card.task };
        } else if (card.state === 'fail') {
          prev = { state: 'fail', label: '未能完成', ico: 'alert-triangle', text: card.error || card.answer || card.task };
        } else if (card.state === 'ask') {
          prev = { state: 'ask', label: '想确认', ico: 'help', text: card.answer || card.task };
        } else {
          prev = { state: 'done', label: '最近答复', ico: 'sparkles', text: card.answer || '任务已完成' };
        }
      }
      if (prev) {
        const flat = flattenMd(prev.text);
        els.vsAnswer.hidden = false;
        els.vsAnswer.dataset.state = prev.state;
        els.vsAnswer.innerHTML = icon(prev.ico) + '<b>' + prev.label + '</b><span>' + esc(flat) + '</span>';
        els.vsAnswer.title = flat;
      } else {
        els.vsAnswer.hidden = true;
        els.vsAnswer.innerHTML = '';
        els.vsAnswer.removeAttribute('data-state');
      }
    }
  }

  function refreshVoiceUI() {
    if (!els.app) return;
    renderVoiceStrip();
    if (S.compact) renderCompact();
    renderChrome();
  }

  async function copyVoiceAnswer(card) {
    if (!card) return;
    const ok = await copyText(card.answer);
    if (!ok) { toast('复制失败，请手动选择文字复制', 'warn', 3200); return; }
    S.copyVoiceId = card.id;
    if (S.copyVoiceTimer) clearTimeout(S.copyVoiceTimer);
    S.copyVoiceTimer = setTimeout(() => {
      S.copyVoiceId = null;
      S.copyVoiceTimer = null;
      if (S.compact) renderCompact();
    }, 1700);
    if (S.compact) renderCompact();
    announce('已复制语音答复');
  }

  /* ── Compact mode: set_compact(true|false) + viewport fallback ────────── */
  function applyCompact(flag, opts) {
    opts = opts || {};
    const next = !!flag;
    if (!els.app) return;
    S.compact = next;
    S.compactAuto = !!opts.auto;
    els.app.dataset.compact = next ? 'true' : 'false';
    if (next) {
      // Settings / full-window UI are unavailable in compact mode; close quietly.
      if (S.view === 'settings') {
        S.view = 'home';
        els.app.dataset.view = 'home';
        els.btnSettings.classList.remove('is-active');
        els.btnSettings.setAttribute('aria-expanded', 'false');
        els.viewSettings.setAttribute('aria-hidden', 'true');
        els.viewSettings.inert = true;
        clearArmedQuit();
        hideFormAlert();
      }
      hideVoiceNotice();
      els.viewHome.setAttribute('aria-hidden', 'true');
      els.viewHome.inert = true;
      els.viewSettings.setAttribute('aria-hidden', 'true');
      els.viewSettings.inert = true;
      els.viewCompact.removeAttribute('aria-hidden');
      els.viewCompact.inert = false;
      S.compactForceScroll = true;
      renderVoiceStrip();
      renderCompact();
      renderChrome();
      if (!opts.silent) announce('已缩小为语音小窗');
      setTimeout(() => { try { if (S.compact) els.cScroll.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }, 80);
    } else {
      els.viewCompact.setAttribute('aria-hidden', 'true');
      els.viewCompact.inert = true;
      els.viewHome.removeAttribute('aria-hidden');
      els.viewHome.inert = false;
      renderVoiceStrip();
      renderChrome();
      if (!opts.silent) announce('已展开完整窗口');
      setTimeout(() => { try { if (!S.compact && S.view === 'home' && S.booted) els.input.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }, 140);
    }
    if (S.mode === 'mock' && !opts.initial) {
      // Preview convenience only: a normal browser tab usually refuses resizeTo; harmless.
      try { window.resizeTo(440, next ? 360 : 700); } catch (e) { /* ignore */ }
    }
  }

  async function setCompact(flag) {
    const want = !!flag;
    if (S.compactPending || !S.booted || S.winPending) return;
    if (want === S.compact) return;
    S.userTouched = true;
    S.compactPending = true;
    let res = null;
    try {
      res = await withTimeout(apiCall('set_compact', want), 7000, '切换窗口大小超时');
    } catch (err) {
      S.compactPending = false;
      toast((want ? '缩小失败：' : '展开失败：') + errText(err), 'error', 4200);
      return;
    }
    S.compactPending = false;
    if (!res || res.ok === false) {
      toast((res && (res.error || res.message)) || (want ? '缩小窗口失败' : '展开窗口失败'), 'error', 4200);
      return;
    }
    applyCompact(want, { auto: false });
  }

  function handleViewportResize() {
    if (!S.booted || S.compactPending || !els.app) return;
    const small = window.innerHeight <= COMPACT_BREAKPOINT_HEIGHT && window.innerWidth <= COMPACT_BREAKPOINT_WIDTH;
    if (small && !S.compact) {
      applyCompact(true, { auto: true, silent: true });
    } else if (!small && S.compact && (S.compactAuto || S.mode === 'real')) {
      applyCompact(false, { auto: true, silent: true });
    }
  }

  async function startVoice(origin) {
    if (S.voicePending || !S.booted) return;
    S.voicePending = true;
    renderChrome();
    if (S.compact) updateCompactVoiceButton();
    let res = null;
    try {
      res = await withTimeout(apiCall('voice_start'), 20000, '启动语音前厅超时');
    } catch (err) {
      S.voicePending = false;
      renderChrome();
      if (S.compact) renderCompact();
      const msg = errText(err);
      if (origin === 'settings') showVoiceStatus('fail', msg);
      toast('语音前厅启动失败：' + msg, 'error', 5200);
      return;
    }
    S.voicePending = false;
    renderChrome();
    if (res && res.ok) {
      const v = S.voice;
      const already = !!res.already_running;
      if (res.language) v.language = String(res.language);
      else if (!v.language) v.language = DEFAULT_VOICE_LANGUAGE;
      if (typeof res.running === 'boolean') v.running = res.running;
      const text = already ? '语音前厅已在运行（独立窗口），按 Ctrl+C 停止' : '语音前厅已启动（独立窗口），按 Ctrl+C 停止';
      if (!already) {
        v.running = true;
        v.state = 'connecting';
        v.message = text;
        v.partial = '';
        v.speechActive = false;
        v.lastFinalExecuting = false;
        v.lastFinalQueued = false;
        v.queued = [];
      } else {
        v.running = true;
        if (v.state === 'idle' || v.state === 'exited' || v.state === 'error') v.state = 'listening';
        v.message = text;
      }
      if (origin === 'home') showVoiceNotice(text);
      else if (origin === 'settings') { showVoiceStatus('ok', text); toast(text, 'voice', 5600); }
      // compact: the inline status pill / transcript already reflect connecting/listening — no toast noise.
      refreshVoiceUI();
      announce(text);
    } else {
      const msg = (res && (res.message || res.error)) || '启动语音前厅失败，请稍后重试';
      if (origin === 'settings') showVoiceStatus('fail', msg);
      toast(msg, 'error', 5600);
      if (S.compact) renderCompact();
    }
  }

  /* ── Window controls / data dir / quit ────────────────────────────────── */
  async function winMinimize() {
    if (S.winPending) return;
    S.winPending = true;
    try {
      const res = await withTimeout(apiCall('minimize'), 6000, '最小化超时');
      if (!res || res.ok === false) {
        const msg = (res && (res.error || res.message)) || '最小化失败';
        if (S.mode === 'mock') showCover('minimize'); else toast('最小化失败：' + msg, 'error', 3800);
      } else if (S.mode === 'mock') {
        showCover('minimize');
      }
    } catch (err) {
      if (S.mode === 'mock') showCover('minimize'); else toast('最小化失败：' + errText(err), 'error', 3800);
    }
    S.winPending = false;
  }
  async function winHide() {
    if (S.winPending) return;
    S.winPending = true;
    try {
      const res = await withTimeout(apiCall('hide_window'), 6000, '收起窗口超时');
      if (!res || res.ok === false) {
        const msg = (res && (res.error || res.message)) || '收起窗口失败';
        if (S.mode === 'mock') showCover('hide'); else toast('收起窗口失败：' + msg, 'error', 3800);
      } else if (S.mode === 'mock') {
        showCover('hide');
      }
    } catch (err) {
      if (S.mode === 'mock') showCover('hide'); else toast('收起窗口失败：' + errText(err), 'error', 3800);
    }
    S.winPending = false;
  }
  async function openDataDir() {
    if (S.winPending) return;
    S.winPending = true;
    try {
      const res = await withTimeout(apiCall('open_data_dir'), 8000, '打开数据目录超时');
      if (res && res.ok === false) throw new Error(res.error || res.message || '打开失败');
      toast(S.mode === 'mock' ? '已打开数据目录（演示）' : '已打开数据目录', 'success', 3000, { detail: (res && res.path) || (S.paths && S.paths.data) || '' });
    } catch (err) {
      toast('打开数据目录失败：' + errText(err), 'error', 4200);
    }
    S.winPending = false;
  }
  async function quitApp() {
    if (!S.quitArmed) {
      S.quitArmed = true;
      els.quitLabel.textContent = '再次点击确认退出';
      els.btnQuit.classList.add('is-armed');
      if (S.quitTimer) clearTimeout(S.quitTimer);
      S.quitTimer = setTimeout(() => {
        S.quitTimer = null;
        if (S.view === 'settings') clearArmedQuit();
      }, 3600);
      return;
    }
    clearArmedQuit();
    if (S.mode === 'mock') { showCover('quit'); return; }
    try {
      const res = await withTimeout(apiCall('quit_app'), 6000, '退出超时');
      if (res && res.ok === false) toast('退出失败：' + (res.error || res.message || '未知错误'), 'error', 4400);
    } catch (err) {
      toast('退出失败：' + errText(err), 'error', 4400);
    }
  }
  function showCover(kind) {
    const meta = {
      minimize: {
        icon: 'minus', title: '已最小化（演示）',
        text: '演示模式下窗口不会真的最小化；在真实应用中，窗口会缩到任务栏，任务继续在后台执行。',
        btn: '回到落子'
      },
      hide: {
        icon: 'window', title: '落子已收起到托盘',
        text: '演示模式下窗口不会真的隐藏；在真实应用中，点击托盘图标即可唤回，后台任务与队列不受影响。',
        btn: '回到落子'
      },
      quit: {
        icon: 'power', title: '已退出落子（演示）',
        text: '演示模式：应用并未真正退出。真实应用中，退出会停止后台任务队列。',
        btn: '重新打开落子'
      }
    }[kind] || {};
    S.coverKind = kind;
    els.coverIcon.innerHTML = icon(meta.icon || 'window');
    els.coverTitle.textContent = meta.title || '落子';
    els.coverText.textContent = meta.text || '';
    els.coverBackLabel.textContent = meta.btn || '回到落子';
    els.cover.hidden = false;
    setTimeout(() => { try { els.btnCoverBack.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }, 60);
  }
  function hideCover() {
    const kind = S.coverKind;
    S.coverKind = null;
    els.cover.hidden = true;
    if (kind === 'quit') {
      try { location.reload(); } catch (e) { /* ignore */ }
      return;
    }
    setTimeout(() => { try { if (S.view === 'home' && !S.compact) els.input.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }, 40);
  }

  /* ── Boot ─────────────────────────────────────────────────────────────── */
  function setBootLoading(text) {
    els.boot.classList.remove('is-done');
    els.boot.removeAttribute('aria-hidden');
    els.boot.dataset.state = 'loading';
    document.documentElement.dataset.boot = 'loading';
    els.bootText.textContent = text || '正在唤醒落子…';
  }
  function showBootError(message) {
    S.bootError = String(message || '未知错误');
    S.booted = false;
    els.app.dataset.mode = 'boot';
    els.boot.classList.remove('is-done');
    els.boot.removeAttribute('aria-hidden');
    els.boot.dataset.state = 'error';
    document.documentElement.dataset.boot = 'error';
    els.bootErrorTitle.textContent = '没能连接到本地服务';
    els.bootErrorDetail.textContent = S.bootError;
  }
  function resetRuntimeState() {
    if (S.pollTimer) { clearTimeout(S.pollTimer); S.pollTimer = null; }
    if (S.bootHintTimer) { clearTimeout(S.bootHintTimer); S.bootHintTimer = null; }
    S.polling = false;
    S.cursor = 0;
    S.clear = loadClear();
    S.tasks = [];
    S.queue = [];
    S.serverRunning = false;
    S.currentTask = null;
    S.offline = false;
    S.pollFailures = 0;
    S.lastSubmitAt = 0;
    S.submitting = false;
    S.voicePending = false;
    S.testPending = false;
    S.saving = false;
    S.clearing = false;
    S.testResult = null;
    S.bootHistory = [];
    S.bootStatus = null;
    S.newCardId = null;
    S.newStepKey = null;
    S.copyCardId = null;
    S.answerOpen = {};
    S.answerOverflow = {};
    S.follow = true;
    S.smoothScroll = false;
    S.userTouched = false;
    S.autoDemoStarted = false;
    S.demoSkipped = false;
    S.lastAnswerInfo = null;
    S.quitArmed = false;
    S.booted = false;
    // v2.1 — compact + voice records
    S.compact = false;
    S.compactPending = false;
    S.compactAuto = false;
    S.bootCompact = false;
    S.compactForceScroll = false;
    S.copyVoiceId = null;
    if (S.copyVoiceTimer) { clearTimeout(S.copyVoiceTimer); S.copyVoiceTimer = null; }
    if (S.resizeTimer) { clearTimeout(S.resizeTimer); S.resizeTimer = null; }
    S.voice = makeVoiceState();
    if (els.app) { els.app.dataset.compact = 'false'; els.app.dataset.voice = 'off'; }
    if (els.viewCompact) { els.viewCompact.setAttribute('aria-hidden', 'true'); els.viewCompact.inert = true; }
    if (els.viewHome) { els.viewHome.removeAttribute('aria-hidden'); els.viewHome.inert = false; }
    if (els.voiceStrip) els.voiceStrip.hidden = true;
    hideVoiceNotice();
    clearVoiceStatus();
  }

  function applyBootstrap(b) {
    const settings = normalizeSettings(b && b.settings);
    S.settings = settings;
    S.hasKey = !!(b && (b.has_api_key === true || (b.has_api_key == null && (b.api_key_configured === true || b.has_api_key === true))));
    if (b && Array.isArray(b.allowed_models) && b.allowed_models.length) S.allowedModels = b.allowed_models.map(String);
    else S.allowedModels = Object.keys(MODEL_META);
    S.version = String((b && b.version) || '0.2.1');
    S.appName = String((b && b.app_name) || '落子 Luozi v2');
    S.paths = Object.assign({ data: '', logs: '', traces: '', sandbox: '' }, (b && b.paths) || {});
    S.frozen = !!(b && b.frozen);
    S.voiceModel = String((b && b.voice_model) || DEFAULT_VOICE_MODEL);
    S.bootHistory = b && Array.isArray(b.history) ? b.history : [];
    S.bootStatus = b && b.status && typeof b.status === 'object' ? b.status : null;
    // v2.1 — initial window mode + voice front-desk snapshot (events replay overrides it).
    S.bootCompact = !!(b && b.compact === true);
    const bv = b && b.voice && typeof b.voice === 'object' ? b.voice : null;
    let bRunning = bv && typeof bv.running === 'boolean' ? bv.running : !!(b && b.voice_running === true);
    let bState = String((bv && bv.state) || (b && b.voice_state) || (bRunning ? 'listening' : 'idle'));
    if (bState === 'stopped') bState = 'exited';
    if (!bRunning && bState !== 'error' && bState !== 'exited') bState = 'idle';
    if (bState === 'exited') bRunning = false;
    S.voice.running = bRunning;
    S.voice.state = bState;
    S.voice.language = String((bv && bv.language) || (b && b.voice_language) || DEFAULT_VOICE_LANGUAGE);
    S.voice.message = '';
    S.voice.boot = { running: bRunning, state: bState, language: S.voice.language };
    resetDraftFromSaved();
    updateStaticUI();
    syncFormUI();
    hideFormAlert();
    renderTestResult();
  }

  function updateStaticUI() {
    els.aboutVersion.textContent = 'v' + S.version;
    els.footerVersion.textContent = 'v' + S.version;
    const data = S.paths && S.paths.data ? String(S.paths.data) : '';
    els.dataDirText.textContent = data || '未提供数据目录';
    els.dataDirText.title = data;
    const chip = document.querySelector('.model-chip');
    if (chip) chip.innerHTML = icon('wave') + '<span>' + esc(S.voiceModel) + '</span>';
    // model options (ensure current F.model / saved model are selectable)
    const list = modelOptionList();
    els.modelSelect.innerHTML = list.map((m) => '<option value="' + esc(m) + '">' + esc((MODEL_META[m] && MODEL_META[m].option) || m) + '</option>').join('');
    syncModelHint();
  }

  function finishBoot() {
    S.booted = true;
    S.bootError = '';
    els.app.dataset.mode = S.mode;
    els.boot.classList.add('is-done');
    els.boot.setAttribute('aria-hidden', 'true');
    document.documentElement.dataset.boot = 'ready';
    S.follow = true;
    S.smoothScroll = false;
    renderFeed({ preserve: false });
    renderQueue();
    renderTestResult();
    renderChrome();
    refreshVoiceUI();
    // Initial layout: compact when the backend says so, ?compact=1, or the viewport is small.
    const forceCompact = qs.get('compact') === '1';
    const smallVp = window.innerHeight <= COMPACT_BREAKPOINT_HEIGHT && window.innerWidth <= COMPACT_BREAKPOINT_WIDTH;
    const bootCompact = S.bootCompact === true || forceCompact || (smallVp && qs.get('compact') !== '0');
    applyCompact(bootCompact, { auto: smallVp && S.bootCompact !== true && !forceCompact, initial: true, silent: true });
    schedulePoll();
    setTimeout(() => {
      try {
        if (!S.compact && S.view === 'home' && S.booted) els.input.focus({ preventScroll: true });
      } catch (e) { /* ignore */ }
    }, 420);
    if (S.mode === 'mock' && !S.compact) setTimeout(startAutoDemo, 480);
  }

  async function boot() {
    S.bootAttempt += 1;
    resetRuntimeState();
    els.app.dataset.mode = 'boot';
    setBootLoading('正在唤醒落子…');
    const wantMock = FORCE_MOCK || S.forceMockNow;
    const isHttp = location.protocol === 'http:' || location.protocol === 'https:';
    // When the page is served over HTTP (real pywebview app) or ?real=1 was requested,
    // a missing bridge is an error — never silently fall back to mock data.
    const needBridge = !wantMock && (isHttp || FORCE_REAL);
    let real = false;
    if (!wantMock) {
      const waitMs = bridgeWaitMs();
      if (isHttp && waitMs > 3000) {
        setBootLoading('正在连接本地服务…');
        if (S.bootHintTimer) clearTimeout(S.bootHintTimer);
        S.bootHintTimer = setTimeout(() => {
          S.bootHintTimer = null;
          if (S.mode !== 'mock' && !S.booted && els.boot.dataset.state === 'loading') {
            els.bootText.textContent = '正在等待本地服务就绪，首次启动可能稍慢…';
          }
        }, 2600);
      }
      real = await waitForBridge(waitMs);
      if (S.bootHintTimer) { clearTimeout(S.bootHintTimer); S.bootHintTimer = null; }
    }
    if (real) {
      S.mode = 'real';
      try {
        setBootLoading('正在连接本地服务…');
        let b = null;
        let lastErr = null;
        // Retry policy:
        //  * NO_API (bridge object present but AppApi methods not injected yet) → keep waiting
        //    for `api.bootstrap` to become callable, up to ~9s, instead of erroring out early;
        //  * any other bootstrap failure → one automatic retry, then surface the error.
        const apiDeadline = now() + 9000;
        let hardFailures = 0;
        let noApiWaits = 0;
        for (let attempt = 0; attempt < 14; attempt++) {
          try {
            b = await withTimeout(apiCall('bootstrap'), 9000, 'bootstrap 调用超时（9 秒）');
            if (b && b.ok !== false) break;
            lastErr = new Error((b && (b.error || b.message)) || 'bootstrap 返回失败');
            b = null;
            hardFailures += 1;
            if (hardFailures >= 2) break;
          } catch (err) {
            lastErr = err;
            b = null;
            if (err && err.code === 'NO_API') {
              if (now() >= apiDeadline || noApiWaits >= 10) break;
              noApiWaits += 1;
              setBootLoading('正在等待本地服务接口就绪…');
              // Keep listening for the bridge until `api.bootstrap` is a function.
              await waitForBridge(Math.max(300, Math.min(1500, apiDeadline - now())));
              await sleep(320);
              continue;
            }
            hardFailures += 1;
            if (hardFailures >= 2) break;
          }
          setBootLoading('本地服务启动中，正在重试…');
          await sleep(650);
        }
        if (!b) throw lastErr || new Error('bootstrap 返回失败');
        applyBootstrap(b);
        setBootLoading('正在同步任务记录…');
        await initialPoll();
        finishBoot();
      } catch (err) {
        if (err && err.code === 'NO_API') {
          showBootError('本地服务已连接，但接口尚未就绪（' + errText(err) + '）。首次启动时接口注入可能稍慢，请点击「重试连接」再等几秒。');
        } else {
          showBootError('无法完成后端初始化：' + errText(err));
        }
      }
    } else if (needBridge) {
      if (isHttp) {
        showBootError('等待本地服务超时：window.pywebview.api 尚未就绪（约 ' + Math.round(bridgeWaitMs() / 1000) + ' 秒）。请点击「重试连接」再等几秒；若仍失败，请确认应用是由 LuoziV2 桌面端（python -m luozi_v2.app / LuoziV2.exe）启动的。');
      } else {
        showBootError('未检测到 pywebview 桥接（window.pywebview.api 不可用）。请通过 python -m luozi_v2.app 启动桌面应用，或点击下方「以演示模式预览」。');
      }
    } else {
      S.mode = 'mock';
      try {
        setBootLoading('正在准备演示预览…');
        await sleep(Math.min(220, Math.max(40, 200 / QUERY_SPEED)));
        const b = await apiCall('bootstrap');
        applyBootstrap(b);
        await initialPoll();
        finishBoot();
      } catch (err) {
        showBootError('Mock 预览初始化失败：' + errText(err));
      }
    }
  }

  function startAutoDemo() {
    if (S.mode !== 'mock' || !AUTO_DEMO || S.autoDemoStarted) return;
    // The compact voice window and the mock voice flow never mix with the typed auto demo.
    if (S.compact || S.voice.running || S.voice.state === 'executing') return;
    S.autoDemoStarted = true;
    const speed = Math.max(0.5, QUERY_SPEED);
    const skipNow = () => !S.booted || S.view !== 'home' || S.compact || S.voice.running || S.voice.state === 'executing' || S.userTouched || S.demoSkipped;
    setTimeout(() => {
      if (skipNow()) { S.demoSkipped = true; return; }
      submitTask('打开计算器，计算 12 + 34，告诉我结果', { auto: true });
    }, Math.round(650 / speed));
    setTimeout(() => {
      if (skipNow()) return;
      if (!findActiveCard() && !S.queue.length) return;
      submitTask('打开电赛小组的聊天框', { auto: true });
    }, Math.round(2250 / speed));
  }

  /* ── Input helpers ────────────────────────────────────────────────────── */
  function autoGrowInput() {
    const ta = els.input;
    if (!ta) return;
    ta.style.height = 'auto';
    const natural = ta.scrollHeight;
    const next = Math.min(86, Math.max(43, natural));
    ta.style.height = next + 'px';
    ta.style.overflowY = natural > 86 ? 'auto' : 'hidden';
  }
  function updateCharCount() {
    const n = els.input.value.length;
    els.charCount.hidden = n === 0;
    els.charCount.textContent = n + ' / ' + MAX_INPUT;
  }
  let draftTimer = null;
  function saveDraftNow(value) {
    safeStoreSet(LS_DRAFT, value || '');
  }
  function scheduleDraftSave() {
    if (draftTimer) clearTimeout(draftTimer);
    draftTimer = setTimeout(() => { draftTimer = null; saveDraftNow(els.input.value); }, 220);
  }
  function fillInput(text) {
    S.userTouched = true;
    els.input.value = String(text || '');
    saveDraftNow(els.input.value);
    autoGrowInput();
    updateCharCount();
    updateComposerState();
    try { els.input.focus({ preventScroll: true }); els.input.setSelectionRange(els.input.value.length, els.input.value.length); } catch (e) { /* ignore */ }
  }

  /* ── Event binding ────────────────────────────────────────────────────── */
  function bindEvents() {
    // Titlebar
    els.btnSettings.addEventListener('click', () => { if (S.view === 'home') openSettings(); else closeSettings(); });
    els.btnMinimize.addEventListener('click', winMinimize);
    els.btnClose.addEventListener('click', winHide);
    if (els.btnCompact) els.btnCompact.addEventListener('click', () => { S.userTouched = true; setCompact(true); });
    if (els.btnExpand) els.btnExpand.addEventListener('click', () => { S.userTouched = true; setCompact(false); });

    // Compact voice mini window
    if (els.btnVoiceCompact) els.btnVoiceCompact.addEventListener('click', () => { S.userTouched = true; setCompact(true); });
    if (els.cBtnExpand) els.cBtnExpand.addEventListener('click', () => { S.userTouched = true; setCompact(false); });
    if (els.cBtnVoice) els.cBtnVoice.addEventListener('click', () => { S.userTouched = true; startVoice('compact'); });
    if (els.cScroll) {
      els.cScroll.addEventListener('click', (e) => {
        const target = e.target && e.target.closest ? e.target.closest('[data-caction]') : null;
        if (!target) return;
        const action = target.getAttribute('data-caction');
        const vid = target.getAttribute('data-vid');
        const card = S.voice.tasks.find((c) => c.id === vid);
        if (action === 'copy-voice' && card) {
          copyVoiceAnswer(card);
        } else if (action === 'toggle-voice-answer' && card) {
          card.answerOpen = !card.answerOpen;
          S.compactForceScroll = true;
          renderCompact();
        }
      });
    }
    window.addEventListener('resize', () => {
      if (S.resizeTimer) clearTimeout(S.resizeTimer);
      S.resizeTimer = setTimeout(() => { S.resizeTimer = null; handleViewportResize(); }, 140);
    });

    // Composer
    els.btnSubmit.addEventListener('click', () => { S.userTouched = true; submitTask(els.input.value); });
    els.btnVoice.addEventListener('click', () => { S.userTouched = true; startVoice('home'); });
    els.btnCloseVoiceNotice.addEventListener('click', hideVoiceNotice);
    els.input.addEventListener('input', () => {
      S.userTouched = true;
      autoGrowInput();
      updateCharCount();
      updateComposerState();
      scheduleDraftSave();
      if (S.view === 'home') { try { els.input.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }
    });
    els.input.addEventListener('keydown', (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        S.userTouched = true;
        if (!els.input.value.trim()) { nudgeEmpty(); return; }
        submitTask(els.input.value);
      }
    });
    $$('.chip', els.dock || document).forEach((chip) => {
      chip.addEventListener('click', () => fillInput(chip.getAttribute('data-fill') || chip.textContent || ''));
    });

    // Feed delegation
    els.feed.addEventListener('click', (e) => {
      const target = e.target && e.target.closest ? e.target.closest('[data-action]') : null;
      if (!target) return;
      const action = target.getAttribute('data-action');
      const card = target.getAttribute('data-card') ? cardById(target.getAttribute('data-card')) : null;
      if (action === 'toggle-steps' && card) {
        card.stepsOpen = !card.stepsOpen;
        renderFeed({ preserve: true });
      } else if (action === 'toggle-answer' && card) {
        card.answerOpen = !card.answerOpen;
        renderFeed({ preserve: true });
      } else if (action === 'copy-answer' && card) {
        copyAnswer(card);
      } else if (action === 'retry-poll') {
        retryPollNow();
      }
    });
    if (els.btnClearHistory) els.btnClearHistory.addEventListener('click', () => clearHistory(els.btnClearHistory));

    // Boot overlay
    els.btnBootRetry.addEventListener('click', () => { boot(); });
    els.btnBootMock.addEventListener('click', () => {
      S.forceMockNow = true;
      S.bootError = '';
      boot();
    });
    els.btnCoverBack.addEventListener('click', hideCover);

    // Settings navigation
    els.btnBack.addEventListener('click', closeSettings);
    els.btnSettingsClose.addEventListener('click', closeSettings);
    els.viewSettings.addEventListener('keydown', trapTab);
    els.btnAlertClose.addEventListener('click', hideFormAlert);

    // Model
    els.modelSelect.addEventListener('change', () => {
      F.model = els.modelSelect.value;
      syncModelHint();
      handleFormChanged();
    });

    // API key
    els.apiKeyInput.addEventListener('input', () => {
      F.apiKey = els.apiKeyInput.value;
      if (F.apiKey.trim()) F.clearKey = false;
      updateKeyUI();
      handleFormChanged();
    });
    els.btnToggleKey.addEventListener('click', () => {
      F.showKey = !F.showKey;
      updateKeyUI();
      try { els.apiKeyInput.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
    });
    els.btnClearKey.addEventListener('click', () => {
      if (F.clearKey) {
        F.clearKey = false;
      } else if (S.hasKey) {
        F.clearKey = true;
        F.apiKey = '';
        F.showKey = false;
      } else {
        F.apiKey = '';
      }
      updateKeyUI();
      handleFormChanged();
    });

    // Base URL
    els.baseUrlInput.addEventListener('input', () => {
      F.base_url = els.baseUrlInput.value;
      handleFormChanged();
    });
    els.baseUrlInput.addEventListener('blur', () => {
      const normalized = normalizeBaseUrl(els.baseUrlInput.value);
      if (normalized !== els.baseUrlInput.value) {
        els.baseUrlInput.value = normalized;
        F.base_url = normalized;
        handleFormChanged();
      }
    });

    // Test / save / reset
    els.btnTestApi.addEventListener('click', testConnection);
    els.btnSave.addEventListener('click', saveSettings);
    els.btnResetDefaults.addEventListener('click', resetDefaults);

    // Behavior
    els.keepAppsToggle.addEventListener('click', () => {
      F.keep_apps_open = !F.keep_apps_open;
      syncKeepUI();
      handleFormChanged();
    });
    els.maxStepsRange.addEventListener('input', () => {
      F.max_steps = clampInt(els.maxStepsRange.value, 4, 12, 8);
      syncStepsUI();
      handleFormChanged();
    });
    els.btnStepsMinus.addEventListener('click', () => {
      F.max_steps = clampInt(F.max_steps - 1, 4, 12, 8);
      syncStepsUI();
      handleFormChanged();
    });
    els.btnStepsPlus.addEventListener('click', () => {
      F.max_steps = clampInt(F.max_steps + 1, 4, 12, 8);
      syncStepsUI();
      handleFormChanged();
    });

    // Voice (settings) / data / quit
    els.btnVoiceSettings.addEventListener('click', () => { startVoice('settings'); });
    els.btnOpenData.addEventListener('click', openDataDir);
    els.btnQuit.addEventListener('click', quitApp);

    // Global keys
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && S.view === 'settings' && !S.saving && els.cover.hidden) {
        e.preventDefault();
        closeSettings();
      }
    });

    // Re-poll immediately when the window becomes visible again (throttled timers).
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && S.booted && !S.polling) {
        pollOnce();
      }
    });
  }

  function cacheEls() {
    const ids = ['app', 'viewHome', 'viewSettings', 'feed', 'feedInner', 'feedBar', 'feedBarCount', 'btnClearHistory', 'taskInput', 'charCount', 'inputHint', 'inputHintText',
      'btnSubmit', 'submitLabel', 'btnVoice', 'voiceLabel', 'btnSettings', 'btnMinimize', 'btnClose', 'btnBack', 'btnSettingsClose',
      'voiceNotice', 'voiceNoticeText', 'btnCloseVoiceNotice', 'queueTray', 'queueCount', 'queueList', 'statusPill', 'statusText',
      'brandState', 'brandStateText', 'footerModel', 'footerModelText', 'footerKeep', 'footerKeepText', 'footerVersion', 'footerMode',
      'boot', 'bootLoading', 'bootError', 'bootText', 'bootErrorTitle', 'bootErrorDetail', 'btnBootRetry', 'btnBootMock',
      'cover', 'coverIcon', 'coverTitle', 'coverText', 'btnCoverBack', 'coverBackLabel', 'toasts', 'srLive',
      'formAlert', 'formAlertText', 'btnAlertClose', 'modelSelect', 'modelBadge', 'modelHint', 'apiKeyInput', 'btnToggleKey', 'eyeIco',
      'keyState', 'keyStateText', 'keyHint', 'btnClearKey', 'btnTestApi', 'testLabel', 'testResult', 'advancedBase', 'baseUrlInput',
      'keepAppsToggle', 'keepAppsDesc', 'maxStepsRange', 'maxStepsVal', 'btnStepsMinus', 'btnStepsPlus', 'btnVoiceSettings',
      'voiceSettingsLabel', 'voiceStatus', 'dataDirText', 'btnOpenData', 'btnQuit', 'quitLabel', 'btnResetDefaults', 'dirtyHint',
      'btnSave', 'saveLabel', 'aboutVersion',
      'settingsTitle', 'composer', 'viewSettings', 'viewHome', 'btnBack',
      // v2.1 — compact voice mini window + full-window voice strip
      'viewCompact', 'compactView', 'btnCompact', 'btnExpand', 'cOrb', 'cLangPill', 'cLangBadge', 'cStatus', 'cStatusText',
      'cScroll', 'cInner', 'cBtnVoice', 'cVoiceIco', 'cVoiceLabel', 'cHint', 'cBtnExpand',
      'voiceStrip', 'vsOrb', 'vsLang', 'vsQueue', 'vsStatus', 'vsStatusText', 'vsText', 'vsAnswer', 'btnVoiceCompact'];
    els = {};
    ids.forEach((id) => { els[id] = el(id); });
    els.input = els.taskInput;
    els.setScroll = el('settingsScroll');
    els.dock = document.querySelector('.dock');
    els.coverBackLabel = els.coverBackLabel || el('coverBackLabel');
  }

  function init() {
    cacheEls();
    // The settings dialog is inert while closed.
    if (els.viewSettings) {
      els.viewSettings.inert = true;
      els.viewSettings.setAttribute('aria-hidden', 'true');
    }
    if (els.viewCompact) {
      els.viewCompact.inert = true;
      els.viewCompact.setAttribute('aria-hidden', 'true');
    }
    if (els.app) { els.app.dataset.compact = 'false'; els.app.dataset.voice = 'off'; }
    if (els.voiceStrip) els.voiceStrip.hidden = true;
    if (els.btnSettings) els.btnSettings.setAttribute('aria-expanded', 'false');
    // Restore draft (never the API key — that is never stored).
    const draft = loadDraft();
    if (draft) els.input.value = draft;
    autoGrowInput();
    updateCharCount();
    updateComposerState();
    bindEvents();
    boot();
  }

  /* ── Debug / test hooks (mock preview only; harmless in real mode) ─────── */
  window.__luozi = {
    version: '0.2.1',
    get mode() { return S.mode; },
    getState: function () {
      return {
        mode: S.mode,
        booted: S.booted,
        view: S.view,
        bootError: S.bootError,
        phase: els.app ? els.app.dataset.phase : 'boot',
        busy: els.app ? els.app.dataset.busy : 'false',
        offline: S.offline,
        cursor: S.cursor,
        queue: S.queue.slice(),
        clear: S.clear,
        tasks: S.tasks.map((c) => ({
          id: c.id, task: c.task, state: c.state, steps: c.steps.length, stepsOpen: c.stepsOpen,
          answer: c.answer, error: c.error, needUser: c.needUser, cleanup: c.cleanup,
          stepsCount: c.stepsCount, elapsed: c.elapsed, answerOpen: c.answerOpen, fromBootstrap: c.fromBootstrap
        })),
        settings: Object.assign({}, S.settings),
        hasKey: S.hasKey,
        form: Object.assign({}, F),
        dirty: isDirty(),
        testResult: S.testResult,
        voicePending: S.voicePending,
        submitting: S.submitting,
        saving: S.saving,
        cover: els.cover && !els.cover.hidden ? S.coverKind : null,
        compact: S.compact,
        compactPending: S.compactPending,
        compactAuto: S.compactAuto,
        voice: {
          running: S.voice.running,
          state: S.voice.state,
          language: S.voice.language,
          message: S.voice.message,
          partial: S.voice.partial,
          speechActive: S.voice.speechActive,
          lastFinal: S.voice.lastFinal,
          lastFinalQueued: S.voice.lastFinalQueued,
          lastFinalExecuting: S.voice.lastFinalExecuting,
          queued: S.voice.queued.map((q) => ({ task: q.task, position: q.position })),
          finals: S.voice.finals.map((f) => f.text),
          tasks: S.voice.tasks.map((c) => ({
            id: c.id, task: c.task, state: c.state, steps: c.steps.length,
            stepSummaries: c.steps.map((s) => s.summary),
            answer: c.answer, error: c.error, needUser: c.needUser, elapsed: c.elapsed,
            stepsCount: c.stepsCount, answerOpen: c.answerOpen
          })),
          lastAnswer: S.voice.lastAnswer
        },
        toasts: els.toasts ? Array.from(els.toasts.children).map((n) => n.textContent) : []
      };
    },
    setCompact: function (flag) { S.userTouched = true; return setCompact(flag); },
    openVoice: function (origin) { return startVoice(origin || 'compact'); },
    submit: function (text) { S.userTouched = true; return submitTask(text); },
    fill: fillInput,
    openSettings: openSettings,
    closeSettings: closeSettings,
    mock: {
      debug: Mock.debug,
      invoke: function (name, args) { return Mock.invoke(name, args); }
    }
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
