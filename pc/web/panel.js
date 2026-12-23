/* 电脑端本机控制台逻辑：轮询 /status，调用 /api/settings、/api/usb */
(function () {
  'use strict';
  var $ = function (s) { return document.querySelector(s); };
  var qs = new URLSearchParams(location.search);
  var token = (qs.get('token') || '').toUpperCase();

  var el = {
    badgeToken: $('#badge-token'), badgePort: $('#badge-port'),
    qr: $('#qr'), wifiUrl: $('#wifi-url'), ipSel: $('#ip-sel'),
    monSel: $('#mon-sel'), wSel: $('#w-sel'), fpsSel: $('#fps-sel'),
    qRange: $('#q-range'), qVal: $('#q-val'), autoQ: $('#auto-q'), inputOn: $('#input-on'),
    discOn: $('#disc-on'), discState: $('#disc-state'),
    monHint: $('#mon-hint'), btnExtend: $('#btn-extend'),
    btnUsb: $('#btn-usb'), usbMsg: $('#usb-msg'), usbQr: $('#usb-qr'), usbQrImg: $('#usb-qr-img'), usbUrl: $('#usb-url'),
    stClients: $('#st-clients'), stFps: $('#st-fps'), stRes: $('#st-res'), stEnc: $('#st-enc'),
    stTarget: $('#st-target'), stBackend: $('#st-backend'),
    footPort: $('#foot-port'), toast: $('#toast'),
    bgLayer: $('#bg'), bgPreview: $('#bg-preview'), bgFile: $('#bg-file'), btnBgPick: $('#btn-bg-pick'),
    btnBgReset: $('#btn-bg-reset'), bgState: $('#bg-state'),
    wanMode: $('#wan-mode'), btnWan: $('#btn-wan'), wanMsg: $('#wan-msg'),
    wanQr: $('#wan-qr'), wanQrImg: $('#wan-qr-img'), wanUrl: $('#wan-url'),
    badgeVer: $('#badge-ver'), updPill: $('#upd-pill'), navUpdTag: $('#nav-upd-tag'),
    updCurrent: $('#upd-current'), updLatest: $('#upd-latest'), updState: $('#upd-state'),
    updBar: $('#upd-bar'), updMsg: $('#upd-msg'), updNotes: $('#upd-notes'), updSrc: $('#upd-src'),
    updAuto: $('#upd-auto'), btnUpdCheck: $('#btn-upd-check'), btnUpdApply: $('#btn-upd-apply'),
  };

  var last = null;            // 上一次 /status
  var qrKey = '';             // 当前二维码对应的 ip
  var usbQrShown = false;
  var dragging = false;       // 拖动滑块期间不被轮询覆盖
  var toastTimer = 0;
  var lastMonKey = '';
  var bgVer = '';             // 当前已应用的背景图版本
  var wanQrKey = '';          // 远程访问二维码对应的地址
  var wanRemote = {};         // 最近一次 /status.remote
  var updRestartNotified = false;

  function toast(msg) {
    el.toast.textContent = msg;
    el.toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.toast.classList.remove('show'); }, 1600);
  }

  function authHeaders(extra) {
    var h = extra || {};
    if (token) h['X-SS-Token'] = token;
    return h;
  }

  function post(path, body) {
    return fetch(path, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body || {}),
    }).then(function (r) { return r.json(); });
  }

  function qualityHint(q) {
    if (q < 45) return '省流';
    if (q < 65) return '流畅';
    if (q < 82) return '均衡';
    return '高清';
  }

  function render(st) {
    last = st;
    document.title = baseTitle + ' · ' + (navTitles[curView] || '') + '（在线 ' + st.clients + '）';
    el.badgeToken.textContent = token || '—';
    el.badgePort.textContent = st.port;
    el.badgeVer.textContent = st.version || '—';
    el.footPort.textContent = st.port;
    renderUpdate(st.update || {});

    // 网络地址下拉
    var ips = st.ips && st.ips.length ? st.ips : ['127.0.0.1'];
    if (el.ipSel.options.length !== ips.length) {
      el.ipSel.innerHTML = '';
      ips.forEach(function (ip) {
        var o = document.createElement('option');
        o.value = ip; o.textContent = ip;
        el.ipSel.appendChild(o);
      });
    }
    if (document.activeElement !== el.ipSel) el.ipSel.value = st.ip;
    if (st.ip) el.ipSel.value = st.ip;

    // 二维码
    if (qrKey !== st.ip) {
      qrKey = st.ip;
      el.qr.src = '/qr.png?ip=' + encodeURIComponent(st.ip) + '&token=' + encodeURIComponent(token) + '&t=' + Date.now();
    }
    el.wifiUrl.textContent = st.wifiUrl;

    // 采集屏幕下拉（单显示时是镜像；有第二块屏时可选扩展屏）
    var mons = st.monitors || [];
    var real = Math.max(0, mons.length - 1);
    var monKey = mons.map(function (m, i) {
      return [i, m.width, m.height, m.is_primary ? 1 : 0, m.virtual ? 1 : 0].join(',');
    }).join('|');
    if (monKey !== lastMonKey) {
      lastMonKey = monKey;
      el.monSel.innerHTML = '';
      mons.forEach(function (m, i) {
        var o = document.createElement('option');
        o.value = String(i);
        if (i === 0) {
          o.textContent = '全部屏幕 (' + m.width + 'x' + m.height + ')';
        } else {
          var tag = m.is_primary ? '主屏' : '扩展屏';
          var virt = m.virtual ? ' · 虚拟显示器' : '';
          o.textContent = '屏幕 ' + i + ' · ' + tag + virt + ' (' + m.width + 'x' + m.height + ')';
        }
        el.monSel.appendChild(o);
      });
    }
    var curMon = st.params.monitor;
    var curObj = mons[curMon];
    el.btnExtend.textContent = real <= 1 ? '一键开启扩展屏' : '切为扩展模式';
    el.btnExtend.style.display = '';
    if (real <= 1) {
      el.monHint.textContent = '当前仅 1 块显示器 → 正在镜像主屏。点右侧按钮自动安装虚拟显示器并切为扩展屏，平板显示独立第二桌面。';
    } else if (curObj && curObj.is_primary === false) {
      el.monHint.textContent = '扩展屏已启用 → 平板显示独立第二桌面（不再复制主屏）。';
    } else if (st.extendedIndex != null) {
      el.monHint.textContent = '已检测到 ' + real + ' 块显示器：在「采集屏幕」选「扩展屏」即可把第二桌面投到平板。';
    } else {
      el.monHint.textContent = '已检测到 ' + real + ' 块显示器，但当前是复制模式。';
    }
    if (document.activeElement !== el.monSel) el.monSel.value = String(st.params.monitor);
    if (document.activeElement !== el.wSel) el.wSel.value = String(st.params.width);
    if (document.activeElement !== el.fpsSel) el.fpsSel.value = String(st.params.fps);
    if (!dragging) {
      el.qRange.value = String(st.params.quality);
      el.qVal.textContent = st.params.quality + ' ' + qualityHint(st.params.quality);
    }
    el.autoQ.checked = !!st.params.auto_quality;
    el.inputOn.checked = !!st.inputEnabled;

    // 自动发现
    var disc = st.discovery || {};
    el.discOn.checked = !!disc.enabled;
    el.discState.textContent = disc.enabled
      ? ('UDP ' + (disc.port || 9472) + ' 已开启 · ' + (disc.autoPair ? '同网设备免扫码自动连接' : '设备可被发现，但需口令'))
      : '已关闭（仍可扫码 / 手动输入连接）';

    // 背景图（默认 /bg；这里更换 = 上传到电脑端，电脑窗口 / 手机页面 / App 默认背景一起变）
    var bg = st.bg || {};
    if (bg.version && bg.version !== bgVer) {
      bgVer = bg.version;
      var bgUrl = bg.url || ('/bg?v=' + encodeURIComponent(bg.version));
      el.bgLayer.style.backgroundImage = 'url("' + bgUrl + '")';
      if (el.bgPreview) el.bgPreview.style.backgroundImage = 'url("' + bgUrl + '")';
      el.bgState.textContent = bg.custom ? '当前：自定义背景（GIF / WebP 会播放）' : '当前：默认背景';
      el.btnBgReset.style.display = bg.custom ? '' : 'none';
    }

    // 状态
    el.stClients.textContent = st.clients;
    var s = st.stats || {};
    el.stFps.textContent = (s.fps || 0).toFixed(0);
    var tf = s.target_fps || 0;
    el.stTarget.textContent = (Math.round(tf) || '—') + (s.auto_fps === false ? ' 固定' : ' 自动');
    el.stRes.textContent = (s.width || 0) + 'x' + (s.height || 0);
    el.stEnc.textContent = (s.encode_ms || 0).toFixed(1);
    el.stBackend.textContent = s.backend || 'mss';

    // USB 状态
    var usb = st.usb || {};
    if (usb.ok && st.usbUrl) {
      el.usbMsg.textContent = usb.message || 'USB 隧道已建立';
      el.usbMsg.className = 'usbmsg ok';
      el.btnUsb.textContent = '重新建立 USB 隧道';
      el.usbQr.style.display = 'flex';
      if (!usbQrShown || el.usbUrl.textContent !== st.usbUrl) {
        usbQrShown = true;
        el.usbUrl.textContent = st.usbUrl;
        el.usbQrImg.src = '/qr.png?usb=1&token=' + encodeURIComponent(token) + '&t=' + Date.now();
      }
    } else {
      if (usb.message) {
        el.usbMsg.textContent = usb.message;
        var bad = /失败|未找到|未检测|错误/.test(usb.message);
        el.usbMsg.className = 'usbmsg ' + (bad ? 'err' : 'warn');
      }
      el.usbQr.style.display = 'none';
      usbQrShown = false;
    }
  }

  function renderUpdate(u) {
    var stateText = {
      idle: '尚未检查', checking: '正在检查更新…', uptodate: '已是最新版本',
      available: '发现新版本', downloading: '正在下载新版…', applying: '正在替换程序…',
      restarting: '正在重启以完成更新…', error: '更新失败'
    };
    var state = u.state || 'idle';
    el.updCurrent.textContent = 'v' + (u.current || '—');
    el.updLatest.textContent = u.latest ? ('v' + u.latest) : '—';
    el.updState.textContent = stateText[state] || state;
    var pct = (u.progress && u.progress.percent) || 0;
    el.updBar.style.width = ['downloading', 'applying', 'restarting'].indexOf(state) >= 0 ? pct + '%'
      : (state === 'uptodate' ? '100%' : '0%');
    var msg = u.message || '';
    if (u.error && msg.indexOf(u.error) < 0) msg += (msg ? ' ' : '') + u.error;
    if (!u.canAutoUpdate && u.available) msg = '当前为源码运行，无法自动替换程序；请从 GitHub 下载新版。' + (msg ? ' ' + msg : '');
    el.updMsg.textContent = msg;
    el.updNotes.textContent = u.notes ? ('更新说明：' + u.notes) : '';
    var src = [];
    if (u.source) src.push('清单来源：' + u.source);
    if (u.size) src.push('安装包 ' + (u.size / 1048576).toFixed(1) + ' MB');
    el.updSrc.textContent = src.join(' · ');
    if (document.activeElement !== el.updAuto) el.updAuto.checked = !!u.auto;
    var busy = ['checking', 'downloading', 'applying', 'restarting'].indexOf(state) >= 0;
    el.btnUpdCheck.disabled = busy;
    el.btnUpdApply.disabled = !(u.available && u.canAutoUpdate && !busy);
    var showNew = !!(u.available && (state === 'available' || state === 'error'));
    el.updPill.classList.toggle('hidden', !showNew);
    el.navUpdTag.classList.toggle('hidden', !showNew);
    if (showNew) el.updPill.textContent = '新版本 v' + u.latest;
    if (state === 'restarting' && !updRestartNotified) {
      updRestartNotified = true;
      try { el.toast.textContent = '新版本已就绪，正在重启以完成更新…'; el.toast.classList.add('show'); } catch (e) {}
    }
  }

  function renderRemote(st) {
    var r = (st && st.remote) || {};
    wanRemote = r;
    if (document.activeElement !== el.wanMode) el.wanMode.value = r.mode || 'auto';
    el.wanMode.disabled = !!(r.enabled || r.busy);
    el.btnWan.disabled = !!r.busy;
    el.btnWan.textContent = r.busy ? '请稍候…' : (r.enabled ? '关闭远程访问' : '开启远程访问');
    var msg = '';
    var cls = 'usbmsg ';
    if (r.busy) {
      msg = r.message || '正在建立远程访问…';
      cls += 'warn';
    } else if (r.active) {
      msg = (r.kind === 'cloudflare' ? '已开启（Cloudflare 隧道，HTTPS）' : '已开启（路由器端口映射）') +
            (r.message ? ' · ' + r.message : '');
      cls += /注意|可能|无法/.test(r.message || '') ? 'warn' : 'ok';
    } else if (r.error) {
      msg = '远程访问未开启：' + r.error;
      cls += 'err';
    } else {
      msg = r.message || '未开启';
      cls += 'warn';
    }
    el.wanMsg.textContent = msg;
    el.wanMsg.className = cls;
    if (r.active && r.url) {
      el.wanQr.style.display = '';
      el.wanUrl.textContent = r.url;
      if (wanQrKey !== r.url) {
        wanQrKey = r.url;
        el.wanQrImg.src = '/qr.png?remote=1&token=' + encodeURIComponent(token) + '&t=' + Date.now();
      }
    } else {
      el.wanQr.style.display = 'none';
      wanQrKey = '';
    }
  }

  function poll() {
    fetch('/status', { cache: 'no-store', headers: authHeaders() })
      .then(function (r) { return r.json(); })
      .then(function (st) { render(st); renderRemote(st); })
      .catch(function () { /* 服务未就绪，下次再试 */ });
  }

  el.btnWan.addEventListener('click', function () {
    if (el.btnWan.disabled) return;
    var want = !wanRemote.enabled;
    el.btnWan.disabled = true;
    post('/api/remote', { enabled: want, mode: el.wanMode.value }).then(function (r) {
      if (r && r.ok === false) toast('操作失败：' + (r.error || '未知错误'));
      else toast(want ? '正在建立远程访问，请稍候…' : '已关闭远程访问');
      setTimeout(poll, 300);
    }).catch(function (e) {
      toast('请求失败：' + e);
      poll();
    });
  });

  // ---------------- 版本更新 ----------------
  el.updPill.addEventListener('click', function () { showView('update'); });
  el.btnUpdCheck.addEventListener('click', function () {
    if (el.btnUpdCheck.disabled) return;
    el.btnUpdCheck.disabled = true;
    toast('正在检查更新…');
    post('/api/update/check', {}).then(function (r) {
      if (r && r.ok === false) toast('检查更新失败：' + (r.error || '网络不可用'));
      else toast(r && r.available ? ('发现新版本 v' + r.latest) : '当前已是最新版本');
      poll();
    }).catch(function (e) { toast('请求失败：' + e); poll(); });
  });
  el.btnUpdApply.addEventListener('click', function () {
    if (el.btnUpdApply.disabled) return;
    post('/api/update/apply', {}).then(function (r) {
      if (r && r.ok) toast('开始下载新版本，完成后会自动重启…');
      else toast('无法自动更新：' + ((r && r.error) || '未知错误'));
      poll();
    }).catch(function (e) { toast('请求失败：' + e); poll(); });
  });
  el.updAuto.addEventListener('change', function () {
    post('/api/update', { auto: !!el.updAuto.checked }).then(function (r) {
      toast(el.updAuto.checked ? '已开启自动更新' : '已关闭自动更新');
      poll();
    }).catch(function (e) { toast('设置失败：' + e); });
  });

  el.wanUrl.addEventListener('click', function () {
    if (!wanRemote.url) return;
    (navigator.clipboard ? navigator.clipboard.writeText(wanRemote.url) : Promise.reject())
      .then(function () { toast('已复制远程访问地址'); })
      .catch(function () { toast(wanRemote.url); });
  });

  // ---------------- 事件 ----------------
  el.ipSel.addEventListener('change', function () {
    post('/api/settings', { ip: el.ipSel.value }).then(function () { qrKey = ''; poll(); });
  });

  el.wifiUrl.addEventListener('click', function () {
    if (!last) return;
    (navigator.clipboard ? navigator.clipboard.writeText(last.wifiUrl) : Promise.reject())
      .then(function () { toast('已复制连接地址'); })
      .catch(function () { toast(last.wifiUrl); });
  });

  el.monSel.addEventListener('change', function () {
    post('/api/settings', { monitor: parseInt(el.monSel.value, 10) }).then(poll);
  });
  el.wSel.addEventListener('change', function () {
    post('/api/settings', { width: parseInt(el.wSel.value, 10) }).then(poll);
  });
  el.fpsSel.addEventListener('change', function () {
    post('/api/settings', { fps: parseInt(el.fpsSel.value, 10) }).then(poll);
  });

  var qTimer = 0;
  function pushQuality() {
    var q = parseInt(el.qRange.value, 10);
    el.qVal.textContent = q + ' ' + qualityHint(q);
    clearTimeout(qTimer);
    qTimer = setTimeout(function () {
      post('/api/settings', { quality: q }).then(function () { dragging = false; poll(); });
    }, 140);
  }
  el.qRange.addEventListener('input', function () { dragging = true; pushQuality(); });
  el.qRange.addEventListener('change', function () { dragging = true; pushQuality(); });

  el.autoQ.addEventListener('change', function () {
    post('/api/settings', { auto_quality: el.autoQ.checked }).then(poll);
  });
  el.inputOn.addEventListener('change', function () {
    post('/api/settings', { input: el.inputOn.checked }).then(poll);
  });
  el.discOn.addEventListener('change', function () {
    post('/api/settings', { discovery: el.discOn.checked }).then(function () {
      toast(el.discOn.checked ? '已开启局域网自动发现' : '已关闭局域网自动发现');
      poll();
    });
  });
  el.btnExtend.addEventListener('click', function () {
    if (el.btnExtend.disabled) return;
    el.btnExtend.disabled = true;
    el.btnExtend.textContent = '正在准备扩展屏…';
    toast('正在准备扩展屏，首次会自动安装虚拟显示器驱动，请稍候…');
    post('/api/display-mode', { mode: 'extend' }).then(function (r) {
      el.btnExtend.disabled = false;
      if (r && r.ok) {
        toast((r.installed ? '已安装虚拟显示器并开启扩展屏' : '已开启扩展屏') +
              (r.refreshHz ? '（虚拟屏 ' + r.refreshHz + 'Hz）' : '') + '，正在采集扩展屏画面');
      } else {
        toast('开启扩展屏失败：' + ((r && r.error) || '未知错误'));
      }
      setTimeout(poll, 500);
    }).catch(function (e) {
      el.btnExtend.disabled = false;
      toast('请求失败：' + e);
      poll();
    });
  });

  // ---------------- 背景图 ----------------
  el.btnBgPick.addEventListener('click', function () {
    try { el.bgFile.value = ''; } catch (e) {}
    el.bgFile.click();
  });
  el.bgFile.addEventListener('change', function () {
    var f = el.bgFile.files && el.bgFile.files[0];
    if (!f) return;
    var isAnim = /gif|webp|apng/i.test(f.type || f.name || '');
    el.bgState.textContent = '正在上传背景图…';
    fetch('/api/bg', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': f.type || 'application/octet-stream' }),
      body: f,
    }).then(function (r) { return r.json(); }).then(function (r) {
      if (r && r.ok) {
        toast(isAnim ? '已更换背景图（动图播放中）' : '已更换背景图');
      } else {
        toast('更换背景失败：' + ((r && r.error) || '未知错误'));
      }
      bgVer = '';
      poll();
    }).catch(function (e) {
      toast('更换背景失败：' + e);
      el.bgState.textContent = '上传失败';
    });
    try { el.bgFile.value = ''; } catch (e) {}
  });
  el.btnBgReset.addEventListener('click', function () {
    el.btnBgReset.disabled = true;
    fetch('/api/bg', { method: 'DELETE', headers: authHeaders() }).then(function (r) { return r.json(); }).then(function (r) {
      el.btnBgReset.disabled = false;
      if (r && r.ok) {
        toast('已恢复默认背景');
        bgVer = '';
        poll();
      } else {
        toast('恢复失败：' + ((r && r.error) || '未知错误'));
      }
    }).catch(function (e) {
      el.btnBgReset.disabled = false;
      toast('恢复失败：' + e);
    });
  });

  el.btnUsb.addEventListener('click', function () {
    el.btnUsb.disabled = true;
    el.btnUsb.textContent = '正在检测设备…';
    el.usbMsg.textContent = '正在执行 adb reverse …';
    el.usbMsg.className = 'usbmsg warn';
    post('/api/usb', {})
      .then(function (res) {
        el.btnUsb.disabled = false;
        el.btnUsb.textContent = res.ok ? '重新建立 USB 隧道' : '建立 USB 隧道';
        qrKey = '';
        poll();
      })
      .catch(function (e) {
        el.btnUsb.disabled = false;
        el.btnUsb.textContent = '建立 USB 隧道';
        el.usbMsg.textContent = '请求失败：' + e;
        el.usbMsg.className = 'usbmsg err';
      });
  });

  // ---------------- 边栏导航 ----------------
  var navItems = [].slice.call(document.querySelectorAll('.nav-item'));
  var views = [].slice.call(document.querySelectorAll('.view'));
  var navNames = navItems.map(function (b) { return b.getAttribute('data-view'); });
  var navTitles = {
    link: '连接手机', display: '画面与性能', bg: '背景图',
    remote: '远程访问', stats: '实时状态', update: '版本更新', guide: '使用说明'
  };
  var baseTitle = '老张的屏幕拓展工具 · 控制台';
  var curView = 'link';

  function showView(name, keepHash) {
    if (navNames.indexOf(name) < 0) name = 'link';
    curView = name;
    navItems.forEach(function (b) { b.classList.toggle('active', b.getAttribute('data-view') === name); });
    views.forEach(function (v) { v.classList.toggle('active', v.id === 'view-' + name); });
    // 标题带上当前页名，便于浏览器标签识别（保留原有「在线 N」后缀）
    var m = /（在线 \d+）$/.exec(document.title);
    document.title = baseTitle + ' · ' + (navTitles[name] || '') + (m ? m[0] : '');
    if (!keepHash) {
      try { history.replaceState(null, '', '#' + name); } catch (e) { location.hash = name; }
    }
  }
  navItems.forEach(function (b) {
    b.addEventListener('click', function () { showView(b.getAttribute('data-view')); });
  });
  // 使用说明里的跳转按钮
  [].slice.call(document.querySelectorAll('.nav-jump')).forEach(function (b) {
    b.addEventListener('click', function () {
      showView(b.getAttribute('data-goto'));
      try { window.scrollTo({ top: 0, behavior: 'smooth' }); } catch (e) { window.scrollTo(0, 0); }
    });
  });
  window.addEventListener('hashchange', function () {
    showView((location.hash || '').replace(/^#/, ''), true);
  });
  showView((location.hash || '').replace(/^#/, '') || 'link', true);

  el.bgLayer.style.backgroundImage = 'url("/bg")';
  if (el.bgPreview) el.bgPreview.style.backgroundImage = 'url("/bg")';
  poll();
  setInterval(poll, 700);
})();
