  /* blitz-unlock:update-badge */
  const installBlitzUnlockBadge = (browserView) => {
    const PATCH_VERSION = "__PATCH_VERSION__";
    // Use the explicit refs path: GitHub's raw CDN keeps the short ``main``
    // alias cached for several minutes, which made manual checks look stale.
    const MANIFEST_URL =
      "https://raw.githubusercontent.com/achrafguemati/blitz-unlock/refs/heads/main/patch-manifest.json";
    const FEED_URL = "https://blitz-main.blitz.gg/latest.yml";
    const RELEASE_URL =
      "https://github.com/achrafguemati/blitz-unlock/releases/latest";
    const DOWNLOAD_URL = "https://blitz.gg/download";
    const CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000;
    const RETRY_INTERVAL_MS = 15 * 60 * 1000;
    const RENDERER_SOURCE = __RENDERER_JSON__;

    const isVersion = (value) =>
      /^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$/.test(String(value || ""));

    const cleanVersion = (value) => {
      const v = String(value || "")
        .replace(/^v/i, "")
        .trim();
      return isVersion(v) ? v : "";
    };

    const cleanUrl = (value, fallback) => {
      try {
        const url = new URL(String(value || ""));
        if (
          url.protocol === "https:" &&
          (/(^|\.)github\.com$/i.test(url.hostname) ||
            /(^|\.)blitz\.gg$/i.test(url.hostname))
        ) {
          return url.toString();
        }
      } catch (e) {}
      return fallback;
    };

    const fetchText = (url) =>
      new Promise((resolve, reject) => {
        const req = require("https").get(
          url,
          // No account, machine, or Blitz-specific headers. The update feed
          // request is indistinguishable from a plain public file download.
          { headers: { Accept: "*/*", "Cache-Control": "no-cache" } },
          (res) => {
            if (res.statusCode < 200 || res.statusCode >= 300) {
              res.resume();
              reject(new Error(`HTTP ${res.statusCode}`));
              return;
            }
            let body = "";
            res.setEncoding("utf8");
            res.on("data", (chunk) => {
              if (body.length < 300000) body += chunk;
            });
            res.on("end", () => resolve(body));
          }
        );
        req.setTimeout(8000, () => req.destroy(new Error("timeout")));
        req.on("error", reject);
      });

    const cache = { payload: null, lastCheck: 0 };
    let retryTimer = null;
    let intervalTimer = null;
    let inFlight = false;

    const basePayload = () => ({
      installed: app.getVersion(),
      patchVersion: PATCH_VERSION,
      latestBlitz: "",
      supportedVersions: [],
      patchLatest: PATCH_VERSION,
      releaseUrl: RELEASE_URL,
      downloadUrl: DOWNLOAD_URL,
      checkedAt: "",
      checking: true,
      error: null,
    });

    const push = () => {
      if (browserView.webContents.isDestroyed()) return;
      const payload = cache.payload || basePayload();
      const source =
        "window.__blitzUnlockUpdate=" +
        JSON.stringify(payload) +
        ";try{window.dispatchEvent(new CustomEvent('blitz-unlock:update',{detail:window.__blitzUnlockUpdate}));}catch(_e){}";
      browserView.webContents.executeJavaScript(source).catch(() => {});
    };

    const scheduleRetry = () => {
      if (retryTimer) return;
      retryTimer = setTimeout(() => {
        retryTimer = null;
        check();
      }, RETRY_INTERVAL_MS);
      if (retryTimer.unref) retryTimer.unref();
    };

    const check = (force) => {
      const now = Date.now();
      if (inFlight) return;
      if (!force && now - cache.lastCheck < 60 * 1000) {
        push();
        return;
      }
      inFlight = true;
      cache.lastCheck = now;

      if (force) {
        cache.payload = Object.assign({}, cache.payload || basePayload(), {
          checking: true,
        });
        push();
      }

      Promise.all([
        fetchText(MANIFEST_URL)
          .then((text) => JSON.parse(text))
          .catch(() => null),
        fetchText(FEED_URL).catch(() => null),
      ])
        .then(([manifest, feedText]) => {
          const previous = cache.payload || basePayload();
          const feedMatch = feedText
            ? feedText.match(/^version:\s*['"]?([^'"\s]+)['"]?\s*$/m)
            : null;

          const supported =
            manifest && Array.isArray(manifest.supported_versions)
              ? manifest.supported_versions.map(cleanVersion).filter(Boolean)
              : previous.supportedVersions || [];

          const latest =
            cleanVersion(feedMatch && feedMatch[1]) ||
            cleanVersion(manifest && manifest.latest_blitz_version) ||
            previous.latestBlitz ||
            "";

          const patchLatest =
            cleanVersion(manifest && manifest.patch_version) ||
            previous.patchLatest ||
            PATCH_VERSION;

          let error = null;
          if (!manifest && !feedText) error = "offline";
          else if (!manifest) error = "manifest";
          else if (!supported.length) error = "manifest";

          cache.payload = {
            installed: app.getVersion(),
            patchVersion: PATCH_VERSION,
            latestBlitz: latest,
            supportedVersions: supported,
            patchLatest,
            releaseUrl: cleanUrl(
              manifest && manifest.release_url,
              RELEASE_URL
            ),
            downloadUrl: cleanUrl(
              manifest && manifest.download_url,
              DOWNLOAD_URL
            ),
            checkedAt: new Date().toISOString(),
            checking: false,
            error,
          };

          push();
          if (error === "offline" || error === "manifest") scheduleRetry();
        })
        .catch(() => {
          cache.payload = Object.assign({}, cache.payload || basePayload(), {
            checking: false,
            checkedAt: new Date().toISOString(),
            error: "offline",
          });
          push();
          scheduleRetry();
        })
        .finally(() => {
          inFlight = false;
        });
    };

    // Manual "Check now": the renderer logs this exact string, which keeps the
    // renderer free of Node/IPC access and out of the network stack.
    browserView.webContents.on("console-message", (event, level, message) => {
      if (message === "blitz-unlock:check") check(true);
    });

    browserView.webContents.on("did-finish-load", () => {
      if (browserView.webContents.isDestroyed()) return;
      const payload = cache.payload || basePayload();
      const source =
        "window.__blitzUnlockUpdate=" +
        JSON.stringify(payload) +
        ";\n" +
        RENDERER_SOURCE;
      browserView.webContents.executeJavaScript(source).catch(() => {});
      check();
    });

    intervalTimer = setInterval(check, CHECK_INTERVAL_MS);
    if (intervalTimer.unref) intervalTimer.unref();

    browserView.webContents.once("destroyed", () => {
      if (intervalTimer) clearInterval(intervalTimer);
      if (retryTimer) clearTimeout(retryTimer);
    });
  };

  installBlitzUnlockBadge(browserView);
