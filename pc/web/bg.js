/* 老张的屏幕拓展工具 · 手机端页面背景图
 * - 默认背景：电脑端 /bg（默认是随包自带的 preview 背景，可在电脑端/控制台更换）
 * - 本机自定义：从手机相册/文件里选一张图片或动图（gif / webp / apng），存 IndexedDB，刷新后仍保留
 * - 恢复默认：清除本机自定义，回到 /bg
 */
(function () {
  'use strict';

  var DB_NAME = 'ss-bg';
  var STORE = 'kv';
  var KEY = 'custom';
  var DEFAULT_URL = '/bg';

  var layer = null;
  var customUrl = null;
  var hasCustom = false;
  var onChangeCb = null;
  var dbPromise = null;

  // ------------------------------------------------------------ IndexedDB（存 Blob，动图也能存）
  function openDb() {
    if (dbPromise) return dbPromise;
    dbPromise = new Promise(function (resolve, reject) {
      try {
        var req = indexedDB.open(DB_NAME, 1);
        req.onupgradeneeded = function () {
          var db = req.result;
          if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
        };
        req.onsuccess = function () { resolve(req.result); };
        req.onerror = function () { reject(req.error || new Error('indexedDB error')); };
      } catch (e) { reject(e); }
    });
    return dbPromise;
  }

  function tx(mode, fn) {
    return openDb().then(function (db) {
      return new Promise(function (resolve, reject) {
        try {
          var t = db.transaction(STORE, mode);
          var store = t.objectStore(STORE);
          var r = fn(store);
          t.oncomplete = function () { resolve(r && 'result' in r ? r.result : undefined); };
          t.onerror = function () { reject(t.error || new Error('tx error')); };
          t.onabort = function () { reject(t.error || new Error('tx abort')); };
        } catch (e) { reject(e); }
      });
    });
  }

  function idbGet() { return tx('readonly', function (s) { return s.get(KEY); }); }
  function idbSet(blob) { return tx('readwrite', function (s) { return s.put(blob, KEY); }); }
  function idbDel() { return tx('readwrite', function (s) { return s.delete(KEY); }); }

  // ------------------------------------------------------------ 应用背景
  function applyLayer() {
    if (!layer) return;
    var url = (hasCustom && customUrl) ? customUrl : DEFAULT_URL;
    layer.style.backgroundImage = 'url("' + url + '")';
  }

  function notify() {
    if (typeof onChangeCb === 'function') {
      try { onChangeCb(!!hasCustom); } catch (e) { /* ignore */ }
    }
  }

  function dropCustomUrl() {
    if (customUrl) {
      try { URL.revokeObjectURL(customUrl); } catch (e) {}
      customUrl = null;
    }
  }

  function useCustomBlob(blob) {
    dropCustomUrl();
    customUrl = URL.createObjectURL(blob);
    hasCustom = true;
    applyLayer();
    notify();
  }

  function init(layerEl, onChange) {
    layer = layerEl;
    onChangeCb = onChange || null;
    applyLayer();
    return idbGet().then(function (blob) {
      if (blob && blob.size > 0) useCustomBlob(blob);
      else notify();
    }).catch(function () { notify(); });
  }

  function isImageFile(file) {
    if (!file) return false;
    if (file.type && file.type.indexOf('image/') === 0) return true;
    return /\.(jpe?g|png|gif|webp|bmp|apng)$/i.test(file.name || '');
  }

  function isAnimated(file) {
    return /gif|webp|apng/i.test((file && (file.type || file.name)) || '');
  }

  // 更换成本机图片/动图：校验 → 存 IndexedDB → 立即生效
  function pickFile(file) {
    if (!isImageFile(file)) return Promise.reject(new Error('请选择图片或动图文件'));
    if (file.size > 64 * 1024 * 1024) return Promise.reject(new Error('文件过大（上限 64MB）'));
    return idbSet(file).then(function () {
      useCustomBlob(file);
      return { animated: isAnimated(file), name: file.name || '' };
    });
  }

  // 恢复默认背景（回到电脑端 /bg）
  function reset() {
    return idbDel().catch(function () {}).then(function () {
      dropCustomUrl();
      hasCustom = false;
      applyLayer();
      notify();
    });
  }

  // 给隐藏 file input + 选择/恢复按钮绑定交互
  function bind(opts) {
    var input = opts.input;
    var pickBtns = opts.pickButtons || [];
    var resetBtns = opts.resetButtons || [];
    var toast = opts.toast || function () {};

    pickBtns.forEach(function (btn) {
      if (!btn) return;
      btn.addEventListener('click', function (ev) {
        if (ev) ev.preventDefault();
        try { input.value = ''; } catch (e) {}
        input.click();
      });
    });

    input.addEventListener('change', function () {
      var file = input.files && input.files[0];
      if (!file) return;
      pickFile(file).then(function (res) {
        toast(res.animated ? '已更换背景图（动图播放中）' : '已更换背景图');
      }).catch(function (e) {
        toast('更换背景失败：' + ((e && e.message) || e));
      });
      try { input.value = ''; } catch (e) {}
    });

    resetBtns.forEach(function (btn) {
      if (!btn) return;
      btn.addEventListener('click', function (ev) {
        if (ev) ev.preventDefault();
        reset().then(function () { toast('已恢复默认背景'); });
      });
    });
  }

  window.SSBg = {
    init: init,
    bind: bind,
    pickFile: pickFile,
    reset: reset,
    hasCustom: function () { return hasCustom; },
    isAnimated: isAnimated
  };
})();
