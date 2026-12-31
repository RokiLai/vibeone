    // =========================================================================
    // Unified In-App QR Camera / Photo / Paste Scanner
    // =========================================================================
    const VibeQrScanner = (() => {
      let activeStream = null;
      let scanTimer = null;
      let scanBusy = false;
      let handlingScan = false;
      let invalidCooldownUntil = 0;
      let jsQrPromise = null;
      let detectorPromise = null;

      function byId(id) {
        return typeof document !== 'undefined' ? document.getElementById(id) : null;
      }

      function parseQrPayload(rawText) {
        return typeof VibeQrApprove !== 'undefined' ? VibeQrApprove.parseQrPayload(rawText) : null;
      }

      function getBarcodeDetector() {
        if (detectorPromise) return detectorPromise;
        detectorPromise = (async () => {
          if (typeof window === 'undefined' || typeof window.BarcodeDetector !== 'function') return null;
          try {
            if (typeof window.BarcodeDetector.getSupportedFormats === 'function') {
              const fmts = await window.BarcodeDetector.getSupportedFormats();
              if (Array.isArray(fmts) && !fmts.includes('qr_code')) return null;
            }
            return new window.BarcodeDetector({ formats: ['qr_code'] });
          } catch (_) {
            return null;
          }
        })();
        return detectorPromise;
      }

      function loadJsQr() {
        if (typeof window !== 'undefined' && typeof window.jsQR === 'function') {
          return Promise.resolve(window.jsQR);
        }
        if (jsQrPromise) return jsQrPromise;
        jsQrPromise = new Promise((resolve, reject) => {
          if (typeof document === 'undefined') {
            reject(new Error('No document'));
            return;
          }
          const script = document.createElement('script');
          script.src = '/vendor/jsQR.min.js';
          script.async = true;
          script.onload = () => {
            if (typeof window.jsQR === 'function') resolve(window.jsQR);
            else {
              jsQrPromise = null;
              reject(new Error('jsQR unavailable'));
            }
          };
          script.onerror = () => {
            jsQrPromise = null;
            reject(new Error('Failed to load jsQR'));
          };
          document.head.appendChild(script);
        });
        return jsQrPromise;
      }

      async function decodeSource(source, srcWidth, srcHeight, maxDim, inversionAttempts) {
        const detector = await getBarcodeDetector();
        if (detector) {
          try {
            const found = await detector.detect(source);
            if (Array.isArray(found) && found.length > 0 && found[0].rawValue) {
              return String(found[0].rawValue);
            }
          } catch (_) {}
        }
        if (!srcWidth || !srcHeight) return '';
        const canvas = byId('qr-scanner-canvas') || document.createElement('canvas');
        const scale = Math.min(1, maxDim / Math.max(srcWidth, srcHeight));
        const w = Math.max(1, Math.round(srcWidth * scale));
        const h = Math.max(1, Math.round(srcHeight * scale));
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext('2d', { willReadFrequently: true }) || canvas.getContext('2d');
        if (!ctx) return '';
        ctx.drawImage(source, 0, 0, w, h);
        const jsQrFn = await loadJsQr();
        const imgData = ctx.getImageData(0, 0, w, h);
        const code = jsQrFn(imgData.data, w, h, { inversionAttempts });
        return code && code.data ? String(code.data) : '';
      }

      function setScannerStatus(msg) {
        const el = byId('qr-scanner-status');
        if (el) el.textContent = msg || '';
      }

      function setScannerError(msg) {
        const el = byId('qr-scanner-error');
        if (!el) return;
        if (msg) {
          el.textContent = msg;
          el.classList.remove('hidden');
        } else {
          el.textContent = '';
          el.classList.add('hidden');
        }
      }

      function stopCamera() {
        if (scanTimer) {
          clearInterval(scanTimer);
          scanTimer = null;
        }
        scanBusy = false;
        if (activeStream) {
          try {
            activeStream.getTracks().forEach((t) => {
              try { t.stop(); } catch (_) {}
            });
          } catch (_) {}
          activeStream = null;
        }
        const video = byId('qr-scanner-video');
        if (video) {
          try { video.pause(); } catch (_) {}
          video.srcObject = null;
        }
      }

      let bindingScan = null;
      function openScanDialog(mode, onCode, t, titleText, hintText) {
        const modal = byId('qr-scanner-modal');
        if (bindingScan || !modal) return;
        const wrapper = document.createElement('dialog');
        const title = modal.querySelector('.font-semibold');
        const hint = title?.nextElementSibling;
        wrapper.style.cssText = 'background:transparent;padding:0;border:none';
        const marker = document.createComment('scanner');
        modal.before(marker);
        wrapper.append(modal);
        document.body.append(wrapper);
        bindingScan = {mode, onCode, t, wrapper, marker, title, hint, oldTitle:title?.textContent, oldHint:hint?.textContent};
        if (title) title.textContent = titleText;
        if (hint) hint.textContent = hintText;
        wrapper.addEventListener('cancel', e => { e.preventDefault(); closeScanner(); });
        wrapper.showModal();
        openScanner();
      }
      function scanBinding(onCode, t) {
        openScanDialog('device_bind', onCode, t, t('扫码绑定电脑'), t('请扫描电脑设置中的工作设备绑定二维码'));
      }
      function scanAccountLogin(onQrId, t) {
        openScanDialog('account_login', onQrId, t, t('扫码登录其他设备'), t('请扫描另一台设备上的账号登录二维码'));
      }
      function scanAny(handlers, t) {
        openScanDialog('any', handlers, t, t('扫一扫'), t('扫描账号登录或电脑绑定二维码'));
      }

      function closeScanner() {
        stopCamera();
        const modal = byId('qr-scanner-modal');
        if (modal) modal.classList.add('hidden');
        if (bindingScan) {
          const {wrapper, marker, title, hint, oldTitle, oldHint} = bindingScan;
          bindingScan = null;
          if (title) title.textContent = oldTitle;
          if (hint) hint.textContent = oldHint;
          marker.replaceWith(modal);
          wrapper.close();
          wrapper.remove();
        }
      }

      async function handleScannedText(rawText, fromLiveVideo = false) {
        if (bindingScan) {
          const {mode, onCode, t} = bindingScan;
          let data;
          try { data = JSON.parse(rawText); } catch (_) {}
          if (mode === 'any') {
            if (data?.v === 1 && data.type === 'account_login' && data.origin === location.origin &&
                typeof data.qr_id === 'string' && /^aqr_[A-Za-z0-9_-]{8,64}$/.test(data.qr_id)) {
              closeScanner();
              if (onCode.onAccountLogin) await onCode.onAccountLogin(data.qr_id);
              return true;
            }
            if (data?.v === 2 && data.type === 'vibeone_device_bind' && data.relay === location.origin &&
                typeof data.host_id === 'string' && data.host_id && typeof data.code === 'string' &&
                /^[A-Z2-9]{4}(-[A-Z2-9]{4}){2}$/.test(data.code)) {
              closeScanner();
              if (onCode.onDeviceBind) await onCode.onDeviceBind(data.code, data.host_id);
              return true;
            }
            setScannerError(t('请扫描当前中继的登录或绑定二维码。'));
            return false;
          }
          if (mode === 'account_login') {
            if (data?.v !== 1 || data.type !== 'account_login' || data.origin !== location.origin ||
                typeof data.qr_id !== 'string' || !/^aqr_[A-Za-z0-9_-]{8,64}$/.test(data.qr_id)) {
              setScannerError(t('请扫描当前中继的账号登录二维码。'));
              return false;
            }
            closeScanner();
            await onCode(data.qr_id);
            return true;
          }
          if (data?.v !== 2 || data.type !== 'vibeone_device_bind' || data.relay !== location.origin ||
              typeof data.host_id !== 'string' || !data.host_id || typeof data.code !== 'string' ||
              !/^[A-Z2-9]{4}(-[A-Z2-9]{4}){2}$/.test(data.code)) {
            setScannerError(t('请扫描当前中继的工作设备绑定二维码。'));
            return false;
          }
          closeScanner();
          await onCode(data.code, data.host_id);
          return true;
        }
        return false;
      }

      function startScanLoop() {
        if (scanTimer) clearInterval(scanTimer);
        const video = byId('qr-scanner-video');
        if (!video) return;
        scanTimer = setInterval(async () => {
          if (scanBusy || handlingScan) return;
          if (!activeStream || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return;
          scanBusy = true;
          try {
            const raw = await decodeSource(video, video.videoWidth, video.videoHeight, 640, 'dontInvert');
            if (raw) {
              if (Date.now() < invalidCooldownUntil) return;
              await handleScannedText(raw, true);
            }
          } catch (_) {
          } finally {
            scanBusy = false;
          }
        }, 160);
      }

      async function openScanner() {
        if (typeof closeSidebar === 'function') closeSidebar();
        if (!bindingScan) return;
        const modal = byId('qr-scanner-modal');
        const pasteBox = byId('qr-scanner-paste-box');
        const pasteInput = byId('qr-scanner-paste-input');
        const video = byId('qr-scanner-video');
        if (!modal) return;

        handlingScan = false;
        invalidCooldownUntil = 0;
        setScannerError('');
        setScannerStatus('正在请求摄像头权限...');
        if (pasteBox) pasteBox.classList.add('hidden');
        if (pasteInput) pasteInput.value = '';
        modal.classList.remove('hidden');

        getBarcodeDetector().then((det) => {
          if (!det) loadJsQr().catch(() => {});
        });

        if (
          typeof navigator === 'undefined' ||
          !navigator.mediaDevices ||
          typeof navigator.mediaDevices.getUserMedia !== 'function'
        ) {
          setScannerStatus('当前环境不支持调用摄像头（需 HTTPS），可拍照/选图或粘贴链接识别');
          if (pasteBox) pasteBox.classList.remove('hidden');
          return;
        }

        try {
          stopCamera();
          const stream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: { ideal: 'environment' } },
            audio: false,
          });
          if (modal.classList.contains('hidden')) {
            stream.getTracks().forEach((t) => {
              try { t.stop(); } catch (_) {}
            });
            return;
          }
          activeStream = stream;
          if (video) {
            video.srcObject = stream;
            await video.play().catch(() => {});
          }
          setScannerStatus(bindingScan ? bindingScan.t('请扫描电脑设置中的工作设备绑定二维码') : '请将镜头对准另一台设备上的 VibeOne 登录二维码');
          startScanLoop();
        } catch (err) {
          const msg = err && err.message ? err.message : (err && err.name ? err.name : 'Permission denied');
          setScannerStatus('当前环境不支持调用摄像头（需 HTTPS），可拍照/选图或粘贴链接识别');
          setScannerError(`无法启动摄像头：${msg}`);
          if (pasteBox) pasteBox.classList.remove('hidden');
        }
      }

      async function decodePhotoFile(file) {
        if (!file) return;
        setScannerError('');
        setScannerStatus('正在验证二维码...');
        const url = URL.createObjectURL(file);
        try {
          const img = await new Promise((resolve, reject) => {
            const el = new Image();
            el.onload = () => resolve(el);
            el.onerror = () => reject(new Error('无法读取该图片，请重试'));
            el.src = url;
          });
          const raw = await decodeSource(
            img,
            img.naturalWidth || img.width,
            img.naturalHeight || img.height,
            1200,
            'attemptBoth'
          );
          if (!raw) {
            setScannerError('未在图片中识别到二维码，请重试');
            setScannerStatus(bindingScan ? bindingScan.t('请扫描电脑设置中的工作设备绑定二维码') : '请将镜头对准另一台设备上的 VibeOne 登录二维码');
            return;
          }
          await handleScannedText(raw, false);
        } catch (err) {
          setScannerError(err?.message || '二维码识别库未就绪，请稍后重试');
        } finally {
          URL.revokeObjectURL(url);
        }
      }

      function bindEvents() {
        const modal = byId('qr-scanner-modal');
        const btnClose = byId('btn-qr-scanner-close');
        const btnPhoto = byId('btn-qr-scanner-photo');
        const fileInput = byId('qr-scanner-file');
        const btnTogglePaste = byId('btn-qr-scanner-toggle-paste');
        const pasteBox = byId('qr-scanner-paste-box');
        const pasteInput = byId('qr-scanner-paste-input');
        const btnPasteGo = byId('btn-qr-scanner-paste-go');

        if (btnClose) btnClose.addEventListener('click', closeScanner);
        if (modal) {
          modal.addEventListener('click', (e) => {
            if (e.target === modal) closeScanner();
          });
        }
        if (btnPhoto && fileInput) {
          btnPhoto.addEventListener('click', () => {
            fileInput.value = '';
            fileInput.click();
          });
          fileInput.addEventListener('change', () => {
            const file = fileInput.files && fileInput.files[0];
            if (file) decodePhotoFile(file);
          });
        }
        if (btnTogglePaste && pasteBox) {
          btnTogglePaste.addEventListener('click', () => {
            const hidden = pasteBox.classList.toggle('hidden');
            if (!hidden && pasteInput) pasteInput.focus();
          });
        }
        const submitPaste = () => {
          const val = (pasteInput?.value || '').trim();
          if (!val) {
            setScannerError('请输入或粘贴二维码链接');
            return;
          }
          handleScannedText(val, false);
        };
        if (btnPasteGo) btnPasteGo.addEventListener('click', submitPaste);
        if (pasteInput) {
          pasteInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              submitPaste();
            }
          });
        }
        if (typeof document !== 'undefined') {
          document.addEventListener('visibilitychange', () => {
            if (document.hidden) stopCamera();
          });
          document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && modal && !modal.classList.contains('hidden')) {
              closeScanner();
            }
          });
        }
        if (typeof window !== 'undefined') {
          window.addEventListener('pagehide', stopCamera);
        }
      }

      if (typeof document !== 'undefined') bindEvents();

      return {
        scanBinding, scanAccountLogin, scanAny, parseQrPayload,
        openScanner,
        closeScanner,
        handleScannedText,
      };
    })();
