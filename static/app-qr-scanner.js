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

      function closeScanner() {
        stopCamera();
        const modal = byId('qr-scanner-modal');
        if (modal) modal.classList.add('hidden');
      }

      async function handleScannedText(rawText, fromLiveVideo = false) {
        const parsed = parseQrPayload(rawText);
        if (!parsed) {
          setScannerError('未识别到有效的 VibeOne 登录二维码');
          if (fromLiveVideo) invalidCooldownUntil = Date.now() + 1400;
          return false;
        }
        handlingScan = true;
        try {
          closeScanner();
          if (parsed.kind === 'direct_login') {
            return await VibeQrApprove.approveDirectLogin(parsed.token);
          }
          return await VibeQrApprove.approveRelayLogin(parsed.token, parsed.origin);
        } finally {
          handlingScan = false;
        }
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
        if (typeof closeSettingsModal === 'function') closeSettingsModal();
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
          setScannerStatus('请将镜头对准另一台设备上的 VibeOne 登录二维码');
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
            setScannerStatus('请将镜头对准另一台设备上的 VibeOne 登录二维码');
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
        const btnSidebarScan = byId('btn-sidebar-scan');
        const btnSettingsScan = byId('btn-settings-qr-scan');
        const btnRevokeOthers = byId('btn-revoke-other-sessions');
        const modal = byId('qr-scanner-modal');
        const btnClose = byId('btn-qr-scanner-close');
        const btnPhoto = byId('btn-qr-scanner-photo');
        const fileInput = byId('qr-scanner-file');
        const btnTogglePaste = byId('btn-qr-scanner-toggle-paste');
        const pasteBox = byId('qr-scanner-paste-box');
        const pasteInput = byId('qr-scanner-paste-input');
        const btnPasteGo = byId('btn-qr-scanner-paste-go');

        if (btnSidebarScan) btnSidebarScan.addEventListener('click', openScanner);
        if (btnSettingsScan) btnSettingsScan.addEventListener('click', openScanner);
        if (btnRevokeOthers && typeof VibeQrApprove !== 'undefined') {
          btnRevokeOthers.addEventListener('click', VibeQrApprove.revokeOtherDirectSessions);
        }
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
        parseQrPayload,
        openScanner,
        closeScanner,
        handleScannedText,
        checkPendingDirectLoginApprove: () =>
          typeof VibeQrApprove !== 'undefined' ? VibeQrApprove.checkPendingDirectLoginApprove() : false,
        checkPendingRelayApproveInDirectMode: () =>
          typeof VibeQrApprove !== 'undefined' ? VibeQrApprove.checkPendingRelayApproveInDirectMode() : false,
        approveDirectLogin: (tok) =>
          typeof VibeQrApprove !== 'undefined' ? VibeQrApprove.approveDirectLogin(tok) : false,
        approveRelayLogin: (tok, orig) =>
          typeof VibeQrApprove !== 'undefined' ? VibeQrApprove.approveRelayLogin(tok, orig) : false,
      };
    })();
