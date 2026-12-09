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
    // The product is distributed for Windows only. The badge still reports
    // status on other platforms, but it never downloads or runs an installer
    // there.
    const INSTALLER_NAME = "install.bat";
    const AUTO_UPDATE_SUPPORTED = process.platform === "win32";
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
          resolve(child);
        });
      });

    const installedLauncherPath = () => {
      const path = require("path");
      const base = process.env.LOCALAPPDATA;
      if (!base) return "";
      return path.join(base, "blitz-unlock", "bin", "blitz.cmd");
    };

    const canUseInstalledLauncher = (releaseVersion) => {
      if (cleanVersion(releaseVersion) === cleanVersion(PATCH_VERSION)) {
        const launcher = installedLauncherPath();
        return !!launcher && require("fs").existsSync(launcher);
      }
      return false;
    };

    const spawnHiddenCommand = (targetPath, args, cwd) => {
      const fs = require("fs");
      const os = require("os");
      const path = require("path");
      const quote = (value) =>
        '"' + String(value).replace(/"/g, '""') + '"';

      const lines = ['Set shell = CreateObject("WScript.Shell")'];
      if (cwd) lines.push("shell.CurrentDirectory = " + quote(cwd));
      const command = ["Chr(34) & " + quote(targetPath) + " & Chr(34)"];
      (args || []).forEach((arg) => {
        command.push('" " & Chr(34) & ' + quote(arg) + " & Chr(34)");
      });
      lines.push("command = " + command.join(" & "));
      lines.push("rc = shell.Run(command, 0, True)");
      lines.push("WScript.Quit rc");

      const dir = fs.mkdtempSync(
        path.join(os.tmpdir(), "blitz-unlock-hidden-")
      );
      const vbsPath = path.join(dir, "run-hidden.vbs");
      fs.writeFileSync(vbsPath, lines.join("\r\n") + "\r\n", "utf8");
      return spawnDetached("wscript.exe", [vbsPath], { windowsHide: true });
    };

    const openLauncher = (launcherPath) => {
      if (process.platform !== "win32") {
        return Promise.reject(
          new Error("automatic updates are available on Windows only")
        );
      }

      return spawnHiddenCommand(launcherPath, ["upgrade"]);
    };

    const openInstaller = (scriptPath) => {
      const path = require("path");

      if (process.platform !== "win32") {
        return Promise.reject(
          new Error("automatic updates are available on Windows only")
        );
      }

      // /c closes the console when the script exits; --yes suppresses the
      // install.bat pause. windowsHide keeps the console off screen entirely.
      return spawnHiddenCommand(
        scriptPath,
        ["--yes"],
        path.dirname(scriptPath)
      );
    };

    const cache = { payload: null, lastCheck: 0 };
    let installerInFlight = false;
    let installerStarted = false;

    const startInstaller = () => {
      if (installerInFlight || installerStarted) return;
      if (!AUTO_UPDATE_SUPPORTED) {
        sendActionResult(
          false,
          "Automatic updates are available on Windows only. Open Release notes to install manually."
        );
        return;
      }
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

      const begin = (childPromise, startMessage) => {
        sendActionResult(true, startMessage);
        return childPromise
          .then((child) => {
            installerStarted = true;
            child.once("exit", (code) => {
              if (code) {
                installerStarted = false;
                sendActionResult(
                  false,
                  "The update stopped before finishing. Open Release notes to install manually."
                );
              }
            });
            sendActionResult(
              true,
              "The update is running in the background. Blitz will restart when it finishes."
            );
          })
          .catch((error) => {
            const reason =
              error && error.message ? error.message : "unknown error";
            sendActionResult(
              false,
              "Could not start the update (" +
                reason +
                "). Open Release notes to install manually."
            );
          })
          .finally(() => {
            installerInFlight = false;
          });
      };

      // When the running patch is already the latest release, the launcher
      // has everything it needs. Skip the wheel download and pip reinstall.
      if (canUseInstalledLauncher(releaseVersion)) {
        return begin(
          openLauncher(installedLauncherPath()),
          "Updating Blitz... This can take a minute or two."
        );
      }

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
          return begin(
            openInstaller(scriptPath),
            "Updating Blitz... This can take a minute or two."
          );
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
      autoUpdate: AUTO_UPDATE_SUPPORTED,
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
            autoUpdate: AUTO_UPDATE_SUPPORTED,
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
