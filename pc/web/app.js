/* 老张的屏幕拓展工具 · 手机端客户端（浏览器 / PWA，Android 与 iOS 通用）
 * 协议：
 *   服务器 -> 客户端：二进制 JPEG 帧；文本 JSON {t:'meta'|'pong'|...}
 *   客户端 -> 服务器：JSON 触控/键盘事件 / ping
 */
(function () {
  'use strict';

  var $ = function (s) { return document.querySelector(s); };

  var stage = $('#stage');
  var canvas = $('#screen');
  var ctx = canvas.getContext('2d', { alpha: false, desynchronized: true });

  var hud = $('#hud'), hudText = $('#hud-text'), hudFps = $('#hud-fps'), hudRtt = $('#hud-rtt');
  var toolbar = $('#toolbar');
  var overlay = $('#overlay'), overlayMsg = $('#overlay-msg');
  var form = $('#connect-form'), inputToken = $('#input-token'), inputHost = $('#input-host');
  var btnCancel = $('#btn-cancel');
  var helpModal = $('#help'), btnHelp = $('#btn-help'), btnHelpTb = $('#btn-help-tb'), btnHelpClose = $('#btn-help-close');
  var kb = $('#kb');
  var toastEl = $('#toast');

  // ------------------------------------------------------------ 状态
  var state = {
    ws: null,
    connected: false,
    manualClose: false,
    token: '',
    host: '',
    frameW: 0,
    frameH: 0,
    inputOn: true,
    frames: 0,
    decoding: false,
    pendingBlob: null,
    reconnectTimer: 0,
    reconnectDelay: 800,
    lastPongAt: 0,
    rtt: 0,
    pingTimer: 0,
    wakeLock: null,
    deviceHz: 0
  };

  // 测量本机屏幕刷新率（用于向电脑端上报“设备帧率上限”）
  function measureRefreshRate(done) {
    var last = performance.now();
    var start = last;
    var samples = [];
    function step(now) {
      samples.push(now - last);
      last = now;
      if (now - start < 700) {
        requestAnimationFrame(step);
        return;
      }
      samples.sort(function (a, b) { return a - b; });
      var med = samples[Math.floor(samples.length / 2)] || 16.7;
      var hz = Math.round(1000 / med);
      state.deviceHz = (hz >= 30 && hz <= 240) ? hz : 60;
      if (done) done(state.deviceHz);
    }
    requestAnimationFrame(step);
  }

  function sendHello() {
    send({
      t: 'hello',
      maxFps: state.deviceHz || 0,
      device: 'web',
      screenW: (window.screen && screen.width) || 0,
      screenH: (window.screen && screen.height) || 0
    });
  }

  var params = new URLSearchParams(location.search);
  state.token = (params.get('token') || localStorage.getItem('ss_token') || '').trim().toUpperCase();
  if (params.get('host')) {
    state.host = params.get('host').trim();
  } else if (params.get('token')) {
    // 扫码 / 远程链接打开：始终连当前访问的地址（局域网 IP 或远程隧道域名）
    state.host = '';
    try { localStorage.removeItem('ss_host'); } catch (e) {}
  } else {
    state.host = (localStorage.getItem('ss_host') || '').trim();
  }
  if (state.token) localStorage.setItem('ss_token', state.token);

  // ------------------------------------------------------------ 小工具
  function show(el) { el.classList.remove('hidden'); }
  function hide(el) { el.classList.add('hidden'); }

  var toastTimer = 0;
  function toast(msg, ms) {
    toastEl.textContent = msg;
    show(toastEl);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { hide(toastEl); }, ms || 1600);
  }

  function setHud(cls, text) {
    hud.classList.remove('warn', 'bad');
    if (cls) hud.classList.add(cls);
    if (text) hudText.textContent = text;
  }

  function send(obj) {
    if (state.ws && state.ws.readyState === 1) {
      try { state.ws.send(JSON.stringify(obj)); } catch (e) { /* ignore */ }
    }
  }

  // ------------------------------------------------------------ 画面布局
  function layout() {
    if (!state.frameW || !state.frameH) return;
    var vw = stage.clientWidth, vh = stage.clientHeight;
    var scale = Math.min(vw / state.frameW, vh / state.frameH);
    var w = Math.max(1, Math.floor(state.frameW * scale));
    var h = Math.max(1, Math.floor(state.frameH * scale));
    canvas.style.width = w + 'px';
    canvas.style.height = h + 'px';
    canvas.style.left = Math.floor((vw - w) / 2) + 'px';
    canvas.style.top = Math.floor((vh - h) / 2) + 'px';
  }
  window.addEventListener('resize', layout);
  window.addEventListener('orientationchange', function () { setTimeout(layout, 120); });

  // ------------------------------------------------------------ 帧解码绘制
  function applyFrame(bmp) {
    show(canvas);
    if (bmp.width !== state.frameW || bmp.height !== state.frameH) {
      state.frameW = bmp.width;
      state.frameH = bmp.height;
      canvas.width = bmp.width;
      canvas.height = bmp.height;
      layout();
    }
    ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height);
    state.frames++;
  }

  function loadViaImg(blob) {
    return new Promise(function (resolve, reject) {
      var url = URL.createObjectURL(blob);
      var im = new Image();
      im.onload = function () { URL.revokeObjectURL(url); resolve(im); };
      im.onerror = function (e) { URL.revokeObjectURL(url); reject(e); };
      im.src = url;
    });
  }

  function decodeBlob(blob) {
    state.decoding = true;
    var p;
    if (window.createImageBitmap) {
      p = createImageBitmap(blob);
    } else {
      p = loadViaImg(blob);
    }
    Promise.resolve(p).then(function (bmp) {
      if (state.connected) applyFrame(bmp);   // 断线后到达的在途帧直接丢弃，不再显示
      if (bmp && bmp.close) { try { bmp.close(); } catch (e) {} }
    }).catch(function () {}).then(function () {
      state.decoding = false;
      if (state.pendingBlob) {
        var next = state.pendingBlob;
        state.pendingBlob = null;
        decodeBlob(next);
      }
    });
  }

  function onBinary(blob) {
    if (!state.connected) return;
    // 解码期间只保留最新一帧，天然丢帧降延迟
    if (state.decoding) { state.pendingBlob = blob; return; }
    decodeBlob(blob);
  }

  // ------------------------------------------------------------ 连接管理
  function buildWsUrl() {
    var proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    var host = state.host || location.host;
    if (host.indexOf('ws://') === 0 || host.indexOf('wss://') === 0) {
      return host.replace(/\/+$/, '') + '/ws?token=' + encodeURIComponent(state.token);
    }
    return proto + '//' + host + '/ws?token=' + encodeURIComponent(state.token);
  }

  /** 断开时清掉最后一帧远程桌面画面，露出背景（返回连接界面） */
  function clearScreen() {
    state.frameW = 0;
    state.frameH = 0;
    state.pendingBlob = null;
    hide(canvas);
  }

  function setConnected(on) {
    state.connected = on;
    if (on) {
      show(hud); show(toolbar);
      setHud('', '已连接');
      hide(overlay);
      requestWakeLock();
    } else {
      hide(toolbar);
      setHud('warn', '连接中');
      clearScreen();
    }
    resetInputState();
  }

  function openSocket(silent) {
    clearTimeout(state.reconnectTimer);
    if (state.ws) {
      try { state.ws.onclose = null; state.ws.close(); } catch (e) {}
      state.ws = null;
    }
    if (!state.token) {
      showOverlay('请输入连接口令', true);
      return;
    }
    setHud('warn', '正在连接');
    show(hud);
    if (silent) {
      overlayMsg.textContent = '连接已断开，正在自动重连 ' + (state.host || location.host) + ' …';
    } else {
      showOverlay('正在连接 ' + (state.host || location.host) + ' …', false);
    }

    var ws;
    try {
      ws = new WebSocket(buildWsUrl());
    } catch (e) {
      scheduleReconnect();
      return;
    }
    ws.binaryType = 'blob';
    state.ws = ws;

    ws.onopen = function () {
      if (state.ws !== ws) return;
      state.reconnectDelay = 800;
      state.manualClose = false;
      setConnected(true);
      startPing();
      sendHello();
      toast('已连接');
    };

    ws.onmessage = function (ev) {
      if (state.ws !== ws) return;
      if (typeof ev.data === 'string') {
        var m;
        try { m = JSON.parse(ev.data); } catch (e) { return; }
        if (m.t === 'meta') {
          state.inputOn = !!m.input;
        } else if (m.t === 'pong') {
          if (typeof m.ts === 'number') {
            state.rtt = Math.max(0, Math.round(performance.now() - m.ts));
            hudRtt.textContent = state.rtt + ' ms';
          }
          state.lastPongAt = Date.now();
        }
      } else {
        onBinary(ev.data);
      }
    };

    ws.onerror = function () { /* onclose 会接着触发 */ };

    ws.onclose = function (ev) {
      if (state.ws !== ws) return;
      state.ws = null;
      var wasConnected = state.connected;
      setConnected(false);
      stopPing();
      if (state.manualClose) {
        showOverlay('已断开连接', true);
        return;
      }
      // 403 = 口令错误，别无限重试
      if (ev.code === 1006 && wasConnected === false && state.reconnectDelay > 3000) {
        // 连续失败多次后提示检查口令/网络
      }
      // 断开后不再卡在远程桌面：清除画面并回到连接表单，同时后台自动重试
      showOverlay('连接已断开，正在自动重连…', true, '停止重连');
      scheduleReconnect();
    };
  }

  function scheduleReconnect() {
    clearTimeout(state.reconnectTimer);
    state.reconnectTimer = setTimeout(function () {
      if (state.manualClose) return;
      state.reconnectDelay = Math.min(4000, state.reconnectDelay + 600);
      openSocket(true);
    }, state.reconnectDelay);
  }

  function startPing() {
    stopPing();
    state.pingTimer = setInterval(function () {
      send({ t: 'ping', ts: Math.round(performance.now() * 100) / 100 });
    }, 2000);
  }
  function stopPing() {
    if (state.pingTimer) { clearInterval(state.pingTimer); state.pingTimer = 0; }
  }

  function requestWakeLock() {
    try {
      if ('wakeLock' in navigator && !state.wakeLock) {
        navigator.wakeLock.request('screen').then(function (wl) {
          state.wakeLock = wl;
          wl.addEventListener('release', function () { state.wakeLock = null; });
        }).catch(function () {});
      }
    } catch (e) {}
  }
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible' && state.connected) requestWakeLock();
  });

  // ------------------------------------------------------------ 浮层
  function showOverlay(msg, showForm, cancelLabel) {
    overlayMsg.textContent = msg;
    if (showForm) {
      show(form);
      inputToken.value = state.token;
      inputHost.value = state.host;
    } else {
      hide(form);
    }
    if (cancelLabel) {
      btnCancel.textContent = cancelLabel;
      show(btnCancel);
    } else {
      hide(btnCancel);
    }
    show(overlay);
  }

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var t = inputToken.value.trim().toUpperCase();
    if (!t) { toast('请输入连接口令'); return; }
    state.token = t;
    state.host = inputHost.value.trim();
    localStorage.setItem('ss_token', state.token);
    localStorage.setItem('ss_host', state.host);
    state.manualClose = false;
    state.reconnectDelay = 800;
    openSocket();
  });

  if (helpModal) {
    [btnHelp, btnHelpTb].forEach(function (b) {
      if (b) b.addEventListener('click', function () { show(helpModal); });
    });
    if (btnHelpClose) btnHelpClose.addEventListener('click', function () { hide(helpModal); });
  }

  btnCancel.addEventListener('click', function () {
    state.manualClose = true;
    clearTimeout(state.reconnectTimer);
    if (state.ws) { try { state.ws.onclose = null; state.ws.close(); } catch (e) {} state.ws = null; }
    clearScreen();
    hide(hud);
    hide(toolbar);
    showOverlay('已停止自动重连，点「连接」重试', true);
  });

  // ------------------------------------------------------------ 帧率统计
  setInterval(function () {
    if (state.connected) {
      hudFps.textContent = state.frames + ' fps';
      if (Date.now() - state.lastPongAt > 6000) {
        hudRtt.textContent = '-- ms';
      }
    }
    state.frames = 0;
  }, 1000);

  // ------------------------------------------------------------ 触控 -> 鼠标
  var leftDown = false;
  var rightDown = false;
  var longPressTimer = 0;
  var longFired = false;
  var movedEnough = false;
  var mode = 'mouse'; // 'mouse' | 'scroll' | 'idle'
  var lastX = 0.5, lastY = 0.5;
  var scrollLastY = 0, scrollAcc = 0;
  var pendingMove = null, moveRaf = 0;

  function resetInputState() {
    clearTimeout(longPressTimer);
    if (leftDown) { send({ t: 'm', a: 'up', x: lastX, y: lastY, b: 'left' }); leftDown = false; }
    if (rightDown) { send({ t: 'm', a: 'up', x: lastX, y: lastY, b: 'right' }); rightDown = false; }
    mode = 'mouse';
    pendingMove = null;
    if (moveRaf) { cancelAnimationFrame(moveRaf); moveRaf = 0; }
  }

  function norm(touch) {
    var r = canvas.getBoundingClientRect();
    var x = (touch.clientX - r.left) / Math.max(1, r.width);
    var y = (touch.clientY - r.top) / Math.max(1, r.height);
    if (x < 0) x = 0; else if (x > 1) x = 1;
    if (y < 0) y = 0; else if (y > 1) y = 1;
    return { x: x, y: y };
  }

  function centroid(touches) {
    var sx = 0, sy = 0;
    for (var i = 0; i < touches.length; i++) { sx += touches[i].clientX; sy += touches[i].clientY; }
    return { x: sx / touches.length, y: sy / touches.length };
  }

  function queueMove(x, y) {
    pendingMove = { x: x, y: y };
    if (!moveRaf) {
      moveRaf = requestAnimationFrame(function () {
        moveRaf = 0;
        if (pendingMove && leftDown) {
          send({ t: 'm', a: 'move', x: pendingMove.x, y: pendingMove.y, b: 'left' });
        }
        pendingMove = null;
      });
    }
  }

  function onTouchStart(e) {
    if (!state.connected || !state.inputOn) return;
    e.preventDefault();
    dismissIdle();

    if (e.touches.length === 1) {
      var p = norm(e.touches[0]);
      lastX = p.x; lastY = p.y;
      movedEnough = false;
      longFired = false;
      mode = 'mouse';
      leftDown = true;
      send({ t: 'm', a: 'down', x: p.x, y: p.y, b: 'left' });
      clearTimeout(longPressTimer);
      longPressTimer = setTimeout(function () {
        if (leftDown && !movedEnough) {
          // 长按 550ms：抬起左键并右键点击
          send({ t: 'm', a: 'up', x: lastX, y: lastY, b: 'left' });
          leftDown = false;
          send({ t: 'm', a: 'click', x: lastX, y: lastY, b: 'right' });
          longFired = true;
          try { navigator.vibrate && navigator.vibrate(12); } catch (err) {}
        }
      }, 550);
    } else if (e.touches.length === 2) {
      clearTimeout(longPressTimer);
      if (leftDown) {
        send({ t: 'm', a: 'up', x: lastX, y: lastY, b: 'left' });
        leftDown = false;
      }
      mode = 'scroll';
      scrollLastY = centroid(e.touches).y;
      scrollAcc = 0;
    }
  }

  function onTouchMove(e) {
    if (!state.connected || !state.inputOn) return;
    e.preventDefault();

    if (mode === 'scroll' && e.touches.length >= 2) {
      var cy = centroid(e.touches).y;
      var dy = scrollLastY - cy; // 手指上滑 => 内容向上滚 => wheel 正值
      scrollLastY = cy;
      scrollAcc += dy;
      var step = 26;
      var notches = Math.trunc(scrollAcc / step);
      if (notches !== 0) {
        scrollAcc -= notches * step;
        send({ t: 'm', a: 'wheel', x: lastX, y: lastY, d: notches });
      }
      return;
    }

    if (e.touches.length === 1 && leftDown && !longFired) {
      var p = norm(e.touches[0]);
      if (!movedEnough) {
        var dx = (p.x - lastX) * state.frameW;
        var dy2 = (p.y - lastY) * state.frameH;
        if (dx * dx + dy2 * dy2 > 36) movedEnough = true;
      }
      if (movedEnough) {
        clearTimeout(longPressTimer);
        lastX = p.x; lastY = p.y;
        queueMove(p.x, p.y);
      }
    }
  }

  function onTouchEnd(e) {
    if (e.touches.length === 0) {
      clearTimeout(longPressTimer);
      if (leftDown) {
        send({ t: 'm', a: 'up', x: lastX, y: lastY, b: 'left' });
        leftDown = false;
      }
      if (rightDown) {
        send({ t: 'm', a: 'up', x: lastX, y: lastY, b: 'right' });
        rightDown = false;
      }
      mode = 'mouse';
      longFired = false;
    } else if (e.touches.length === 1) {
      // 双指松开一根：不重新按键，避免误触
      mode = 'mouse';
      longFired = true;
    }
  }

  stage.addEventListener('touchstart', onTouchStart, { passive: false });
  stage.addEventListener('touchmove', onTouchMove, { passive: false });
  stage.addEventListener('touchend', onTouchEnd, { passive: false });
  stage.addEventListener('touchcancel', onTouchEnd, { passive: false });

  // 桌面浏览器调试：鼠标事件也能用
  stage.addEventListener('mousedown', function (e) {
    if (!state.connected || !state.inputOn) return;
    var p = norm({ clientX: e.clientX, clientY: e.clientY });
    lastX = p.x; lastY = p.y;
    send({ t: 'm', a: 'down', x: p.x, y: p.y, b: e.button === 2 ? 'right' : 'left' });
  });
  stage.addEventListener('mousemove', function (e) {
    if (!state.connected || !state.inputOn || !(e.buttons & 1)) return;
    var p = norm({ clientX: e.clientX, clientY: e.clientY });
    lastX = p.x; lastY = p.y;
    send({ t: 'm', a: 'move', x: p.x, y: p.y, b: 'left' });
  });
  window.addEventListener('mouseup', function (e) {
    if (!state.connected || !state.inputOn) return;
    send({ t: 'm', a: 'up', x: lastX, y: lastY, b: e.button === 2 ? 'right' : 'left' });
  });
  stage.addEventListener('contextmenu', function (e) { e.preventDefault(); });
  stage.addEventListener('wheel', function (e) {
    if (!state.connected || !state.inputOn) return;
    e.preventDefault();
    send({ t: 'm', a: 'wheel', x: lastX, y: lastY, d: e.deltaY > 0 ? -1 : 1 });
  }, { passive: false });

  // ------------------------------------------------------------ 键盘
  var KEYMAP = {
    Enter: 'enter', Tab: 'tab', Escape: 'esc', Backspace: 'backspace', Delete: 'delete',
    ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right',
    Home: 'home', End: 'end', PageUp: 'pageup', PageDown: 'pagedown'
  };

  function focusKeyboard() {
    kb.focus();
    try {
      // 部分安卓浏览器需先 focus 再 value 触发键盘
      kb.value = '';
    } catch (e) {}
  }

  var composing = false;

  kb.addEventListener('compositionstart', function () {
    composing = true;
  });

  // 输入法（拼音/手写等）上屏：只把最终选定的文字发出去，组合中的拼音不发
  kb.addEventListener('compositionend', function (e) {
    composing = false;
    var txt = e.data || '';
    if (txt) send({ t: 'text', text: txt });
    kb.value = '';
  });

  kb.addEventListener('input', function (e) {
    if (composing || e.isComposing) return;
    var v = kb.value;
    if (v && v.length > 0) {
      send({ t: 'text', text: v });
    }
    kb.value = '';
  });

  kb.addEventListener('keydown', function (e) {
    if (e.isComposing || e.keyCode === 229) return; // 输入法组合中
    var k = KEYMAP[e.key];
    if (k) {
      e.preventDefault();
      send({ t: 'k', a: 'tap', k: k });
    }
  });

  kb.addEventListener('compositionend', function () {
    // 组合结束后的文本会走 input 事件
  });

  document.querySelector('#btn-kb').addEventListener('click', function () {
    if (document.activeElement === kb) {
      kb.blur();
    } else {
      focusKeyboard();
    }
  });

  // ------------------------------------------------------------ 工具栏按钮
  document.querySelector('#btn-right').addEventListener('click', function () {
    send({ t: 'm', a: 'click', x: lastX, y: lastY, b: 'right' });
    toast('右键单击');
  });

  Array.prototype.forEach.call(document.querySelectorAll('.tb.mod'), function (btn) {
    btn.addEventListener('click', function () {
      var name = btn.dataset.mod;
      var down = !btn.classList.contains('on');
      btn.classList.toggle('on', down);
      send({ t: 'mod', name: name, down: down });
    });
  });

  Array.prototype.forEach.call(document.querySelectorAll('.tb[data-key]'), function (btn) {
    btn.addEventListener('click', function () {
      send({ t: 'k', a: 'tap', k: btn.dataset.key });
    });
  });

  document.querySelector('#btn-full').addEventListener('click', function () {
    var el = document.documentElement;
    try {
      if (!document.fullscreenElement && el.requestFullscreen) {
        el.requestFullscreen();
      } else if (document.fullscreenElement && document.exitFullscreen) {
        document.exitFullscreen();
      }
    } catch (e) {}
    toast('提示：iPhone 请用「添加到主屏幕」获得全屏');
  });

  document.querySelector('#btn-disconnect').addEventListener('click', function () {
    state.manualClose = true;
    clearTimeout(state.reconnectTimer);
    stopPing();
    if (state.ws) { try { state.ws.close(); } catch (e) {} }
    state.ws = null;
    setConnected(false);
    hide(hud);
    showOverlay('已断开连接', true);
  });

  // 工具栏闲置自动半透明
  var idleTimer = 0;
  function dismissIdle() {
    toolbar.classList.remove('idle');
    clearTimeout(idleTimer);
    idleTimer = setTimeout(function () { toolbar.classList.add('idle'); }, 4000);
  }
  ['click', 'touchstart'].forEach(function (ev) {
    toolbar.addEventListener(ev, function () { dismissIdle(); }, { passive: true });
  });

  // ------------------------------------------------------------ 背景图（默认 /bg，可换本机图片/动图）
  if (window.SSBg) {
    var btnBgReset = $('#btn-bg-reset');
    SSBg.init($('#bg'), function (hasCustom) {
      if (btnBgReset) btnBgReset.classList.toggle('hidden', !hasCustom);
    });
    SSBg.bind({
      input: $('#bg-file'),
      pickButtons: [$('#btn-bg'), $('#btn-bg-pick')],
      resetButtons: [btnBgReset],
      toast: toast
    });
  }

  // ------------------------------------------------------------ 启动
  function boot() {
    layout();
    measureRefreshRate(function () {
      if (state.connected) sendHello();
    });
    if (state.token) {
      openSocket();
    } else {
      showOverlay('请输入连接口令', true);
    }
  }

  // 页面从后台恢复时检查连接
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible' && !state.manualClose && state.token &&
        (!state.ws || state.ws.readyState > 1)) {
      state.reconnectDelay = 800;
      openSocket();
    }
  });

  boot();
})();
