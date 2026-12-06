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
    const INSTALLER_NAME =
      process.platform === "win32" ? "install.bat" : "install.sh";
    // Download the installer for the exact patch version advertised by the
    // manifest. A tag that is not published yet fails closed instead of
    // silently installing an older build.
    const RELEASE_DOWNLOAD_BASE =
      "https://github.com/achrafguemati/blitz-unlock/releases/download/v";
    // GitHub release downloads redirect to a signed githubusercontent host.
    const TRUSTED_DOWNLOAD_HOSTS =
      /(^|\.)(github\.com|githubusercontent\.com)$/i;

    // The badge is injected into an isolated JavaScript world. Page scripts
    // cannot read its closure or patch its console, so they cannot replay the
    // privileged update signal. A fresh per-load token authenticates the
    // renderer-to-main bridge.
    const ISOLATED_WORLD_ID = 1001;
    const BRIDGE_TOKEN = require("crypto").randomBytes(24).toString("hex");
    const CHECK_SIGNAL = "blitz-unlock:check:" + BRIDGE_TOKEN;
    const INSTALLER_SIGNAL = "blitz-unlock:run-installer:" + BRIDGE_TOKEN;

    if (
      typeof browserView.webContents.executeJavaScriptInIsolatedWorld !==
      "function"
    ) {
      console.warn("blitz-unlock: badge disabled (isolated worlds unsupported)");
      return;
    }

    const runInBadgeWorld = (source) =>
      browserView.webContents.executeJavaScriptInIsolatedWorld(
        ISOLATED_WORLD_ID,
        [{ code: source }]
      );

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

    const fetchBuffer = (url, maxBytes, redirects) =>
      new Promise((resolve, reject) => {
        const limit = maxBytes || 2 * 1024 * 1024;
        const remaining = redirects == null ? 5 : redirects;
        const req = require("https").get(
          url,
          // No account, machine, or Blitz-specific headers.
          { headers: { Accept: "*/*", "Cache-Control": "no-cache" } },
          (res) => {
            if ([301, 302, 303, 307, 308].indexOf(res.statusCode) >= 0) {
              res.resume();
              if (remaining <= 0) {
                reject(new Error("too many redirects"));
                return;
              }
              let next = null;
              try {
                next = new URL(res.headers.location, url);
              } catch (e) {}
              if (
                !next ||
                next.protocol !== "https:" ||
                !TRUSTED_DOWNLOAD_HOSTS.test(next.hostname)
              ) {
                reject(new Error("untrusted redirect"));
                return;
              }
              resolve(fetchBuffer(next.toString(), limit, remaining - 1));
              return;
            }
            if (res.statusCode !== 200) {
              res.resume();
              reject(new Error(`HTTP ${res.statusCode}`));
              return;
            }
            const chunks = [];
            let total = 0;
            res.on("data", (chunk) => {
              total += chunk.length;
              if (total > limit) {
                req.destroy(new Error("download too large"));
                return;
              }
              chunks.push(chunk);
            });
            res.on("end", () => resolve(Buffer.concat(chunks)));
          }
        );
        req.setTimeout(20000, () => req.destroy(new Error("timeout")));
        req.on("error", reject);
      });

    const sha256 = (buffer) =>
      require("crypto").createHash("sha256").update(buffer).digest("hex");

    const checksumFor = (text, name) => {
      for (const line of String(text || "").split(/\r?\n/)) {
        const parts = line.trim().split(/\s+/);
        if (
          parts.length >= 2 &&
          parts[1].replace(/^\*/, "") === name &&
          /^[a-f0-9]{64}$/i.test(parts[0])
        ) {
          return parts[0].toLowerCase();
        }
      }
      return "";
    };

    const sendActionResult = (ok, message) => {
      if (browserView.webContents.isDestroyed()) return;
      const detail = JSON.stringify({
        ok: !!ok,
        message: String(message || ""),
      });
      const source =
        "try{window.dispatchEvent(new CustomEvent('blitz-unlock:action-result',{detail:" +
        detail +
        "}));}catch(_e){}";
      runInBadgeWorld(source).catch(() => {});
    };

    const spawnDetached = (command, args, options) =>
      new Promise((resolve, reject) => {
        const child = require("child_process").spawn(
          command,
          args,
          Object.assign({ detached: true, stdio: "ignore" }, options || {})
        );
        child.once("error", reject);
        child.once("spawn", () => {
          child.unref();
          resolve();
        });
      });

    const openInstaller = (scriptPath) => {
      const fs = require("fs");
      const path = require("path");

      if (process.platform === "win32") {
        // A detached console app gets its own visible window on Windows.
        // Run the fixed filename from its own directory so cmd.exe never has
        // to parse an arbitrary temp path.
        return spawnDetached(
          "cmd.exe",
          ["/d", "/k", path.basename(scriptPath)],
          { cwd: path.dirname(scriptPath) }
        );
      }

      if (process.platform === "darwin") {
        return spawnDetached("open", ["-a", "Terminal", scriptPath]);
      }

      const names = [
        "x-terminal-emulator",
        "gnome-terminal",
        "konsole",
        "xfce4-terminal",
        "xterm",
      ];
      const dirs = String(process.env.PATH || "")
        .split(path.delimiter)
        .filter(Boolean);
      let terminal = "";
      for (const dir of dirs) {
        for (const name of names) {
          const candidate = path.join(dir, name);
          try {
            if (fs.statSync(candidate).isFile()) {
              terminal = candidate;
              break;
            }
          } catch (e) {}
        }
        if (terminal) break;
      }
      if (!terminal) {
        return Promise.reject(new Error("no terminal emulator found"));
      }
      const base = path.basename(terminal);
      const args =
        base === "gnome-terminal"
          ? ["--", "bash", scriptPath]
          : base === "xfce4-terminal"
            ? ["-x", "bash", scriptPath]
            : ["-e", "bash", scriptPath];
      return spawnDetached(terminal, args);
    };

    const cache = { payload: null, lastCheck: 0 };
    let installerInFlight = false;
    let installerStarted = false;

    const startInstaller = () => {
      if (installerInFlight || installerStarted) return;
      const releaseVersion =
        cache.payload && cleanVersion(cache.payload.patchLatest);
      if (!releaseVersion) {
        sendActionResult(
          false,
          "Could not determine which release to install. Press Check now and try again."
        );
        return;
      }
      installerInFlight = true;
      sendActionResult(true, "Downloading the verified installer...");
      const releaseBase =
        RELEASE_DOWNLOAD_BASE + releaseVersion + "/";
      Promise.all([
        fetchBuffer(releaseBase + INSTALLER_NAME),
        fetchBuffer(releaseBase + "SHA256SUMS.txt", 128 * 1024),
      ])
        .then(([installer, sums]) => {
          const expected = checksumFor(sums.toString("utf8"), INSTALLER_NAME);
          if (!expected) {
            throw new Error("checksum entry missing");
          }
          if (sha256(installer) !== expected) {
            throw new Error("checksum mismatch");
          }
          const fs = require("fs");
          const os = require("os");
          const path = require("path");
          const dir = fs.mkdtempSync(
            path.join(os.tmpdir(), "blitz-unlock-update-")
          );
          const scriptPath = path.join(dir, INSTALLER_NAME);
          fs.writeFileSync(scriptPath, installer);
          if (process.platform !== "win32") {
            fs.chmodSync(scriptPath, 0o755);
          }
          sendActionResult(
            true,
            "Opening the installer in a terminal window..."
          );
          return openInstaller(scriptPath).then(() => {
            installerStarted = true;
            sendActionResult(
              true,
              "The installer is running in a terminal window. Blitz will restart when it finishes."
            );
          });
        })
        .catch((error) => {
          const reason =
            error && error.message ? error.message : "unknown error";
          const friendly =
            reason === "HTTP 404"
              ? "this release is not published yet"
              : reason;
          sendActionResult(
            false,
            "Could not start the update (" +
              friendly +
              "). Open Release notes to install manually."
          );
        })
        .finally(() => {
          installerInFlight = false;
        });
    };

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
      installing: installerStarted,
      error: null,
    });

    const push = () => {
      if (browserView.webContents.isDestroyed()) return;
      const payload = Object.assign({}, cache.payload || basePayload(), {
        installing: installerStarted,
      });
      const source =
        "window.__blitzUnlockUpdate=" +
        JSON.stringify(payload) +
        ";try{window.dispatchEvent(new CustomEvent('blitz-unlock:update',{detail:window.__blitzUnlockUpdate}));}catch(_e){}";
      runInBadgeWorld(source).catch(() => {});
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

    // Manual "Check now": the renderer logs a tokenised string from the
    // isolated world. Page scripts cannot read the token or patch that world,
    // so they cannot forge either signal.
    browserView.webContents.on("console-message", (event, level, message) => {
      // Electron < 47 passes the message positionally; newer versions expose
      // it on the event object. Support both without trusting page messages.
      const text = message != null ? message : event && event.message;
      if (text === CHECK_SIGNAL) {
        check(true);
        return;
      }
      if (text === INSTALLER_SIGNAL) startInstaller();
    });

    browserView.webContents.on("did-finish-load", () => {
      if (browserView.webContents.isDestroyed()) return;
      const payload = Object.assign({}, cache.payload || basePayload(), {
        installing: installerStarted,
      });
      const source =
        "window.__blitzUnlockBridgeToken=" +
        JSON.stringify(BRIDGE_TOKEN) +
        ";window.__blitzUnlockUpdate=" +
        JSON.stringify(payload) +
        ";\n" +
        RENDERER_SOURCE;
      runInBadgeWorld(source).catch(() => {});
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
