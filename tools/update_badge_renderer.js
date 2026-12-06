(function () {
  "use strict";

  try {
    if (window.__blitzUnlockBadge) return;
    window.__blitzUnlockBadge = true;

    var REPO_RELEASE_URL =
      "https://github.com/achrafguemati/blitz-unlock/releases/latest";
    var DOWNLOAD_URL = "https://blitz.gg/download";
    var BANNER_KEY = "$blitz:unlock:banner-dismissed";
    // Main listens for these tokenised console messages from the isolated
    // badge world. The renderer itself never performs network requests and
    // never runs commands.
    var CHECK_SIGNAL = "blitz-unlock:check";
    var INSTALLER_SIGNAL = "blitz-unlock:run-installer";
    var DEFAULT_ACTION_MESSAGE =
      "Downloads the official, checksum-verified installer and runs it in a terminal window. Blitz will close and reopen.";

    var TONES = {
      ok: {
        dot: "#3ddc84",
        border: "rgba(61,220,132,.32)",
        bg: "rgba(61,220,132,.10)",
        color: "#b7f5d2",
        title: "#d9ffe9",
      },
      warn: {
        dot: "#ffb020",
        border: "rgba(255,176,32,.45)",
        bg: "rgba(255,176,32,.12)",
        color: "#ffe2a8",
        title: "#ffd27a",
      },
      bad: {
        dot: "#ff5c5c",
        border: "rgba(255,92,92,.45)",
        bg: "rgba(255,92,92,.12)",
        color: "#ffc2c2",
        title: "#ff9c9c",
      },
      muted: {
        dot: "#8b93a7",
        border: "rgba(139,147,167,.32)",
        bg: "rgba(139,147,167,.10)",
        color: "#c7ccda",
        title: "#dfe4ee",
      },
    };

    var state = window.__blitzUnlockUpdate || null;
    var action = {
      busy: !!(state && state.installing),
      message: state && state.installing ? "The installer is running in a terminal window." : "",
      color: "#8d96a8",
    };
    var ui = {
      icon: null,
      dot: null,
      shield: null,
      banner: null,
      bannerDot: null,
      bannerTitle: null,
      bannerDetail: null,
      bannerAction: null,
      bannerClose: null,
      panel: null,
      panelBody: null,
      actionButton: null,
      actionStatus: null,
      lastFocus: null,
    };

    function normalize(version) {
      return String(version == null ? "" : version)
        .replace(/^v/i, "")
        .trim();
    }

    function semver(version) {
      var m = normalize(version).match(
        /^(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?$/
      );
      if (!m) return null;
      return [parseInt(m[1], 10), parseInt(m[2], 10), parseInt(m[3], 10)];
    }

    function cmp(a, b) {
      var pa = semver(a) || [0, 0, 0];
      var pb = semver(b) || [0, 0, 0];
      for (var i = 0; i < 3; i++) {
        if (pa[i] !== pb[i]) return pa[i] - pb[i];
      }
      return 0;
    }

    function safeUrl(value, fallback) {
      try {
        var url = new URL(String(value || ""));
        if (
          url.protocol === "https:" &&
          (/(^|\.)github\.com$/i.test(url.hostname) ||
            /(^|\.)blitz\.gg$/i.test(url.hostname))
        ) {
          return url.toString();
        }
      } catch (e) {}
      return fallback;
    }

    function checkedLabel(iso) {
      if (!iso) return "not checked yet";
      var d = new Date(iso);
      if (isNaN(d.getTime())) return "not checked yet";
      try {
        return d.toLocaleString([], {
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        });
      } catch (e) {
        return d.toISOString();
      }
    }

    function statusInfo() {
      var s = state;
      var pv = (s && s.patchVersion) || "";

      if (!s || s.checking) {
        return {
          key: "checking",
          tone: "muted",
          label: "Checking for updates",
          detail: "Looking for Blitz and patch updates...",
          banner: false,
          action: null,
        };
      }

      var installed = normalize(s.installed);
      var latest = normalize(s.latestBlitz);
      var supported = [];
      var seen = {};
      (Array.isArray(s.supportedVersions) ? s.supportedVersions : []).forEach(
        function (v) {
          var n = normalize(v);
          if (semver(n) && !seen[n]) {
            seen[n] = true;
            supported.push(n);
          }
        }
      );

      if (!installed) {
        return {
          key: "unknown",
          tone: "muted",
          label: "Status unavailable",
          detail: "Blitz version could not be read. Blitz still works normally.",
          banner: false,
          action: null,
        };
      }

      if (s.error) {
        return {
          key: "unknown",
          tone: "muted",
          label: "Couldn't check for updates",
          detail:
            s.error === "offline"
              ? "The Blitz version feed is unreachable. No files were changed."
              : "The patch manifest is unreachable. No files were changed.",
          banner: false,
          action: null,
        };
      }

      var installedVerified = supported.indexOf(installed) >= 0;

      if (latest && cmp(latest, installed) > 0) {
        var latestVerified = supported.indexOf(latest) >= 0;
        if (latestVerified) {
          return {
            key: "blitz-ready:" + latest,
            tone: "warn",
            label: "Blitz " + latest + " is ready",
            detail:
              s.autoUpdate === false
                ? "Blitz " +
                  latest +
                  " is verified, but automatic updates are available on Windows only."
                : "Update now to install Blitz " +
                  latest +
                  " and reapply the patches. Blitz will restart automatically.",
            banner: true,
            action: s.autoUpdate === false ? null : "installer",
            hint:
              s.autoUpdate === false
                ? "Open Release notes to install the update manually on this platform."
                : "Blitz auto-update is disabled. The one-click update installs Blitz " +
                  latest +
                  " and reapplies the patches. If patching fails, Blitz stays on the new build and runs normally without patches.",
          };
        }
        return {
          key: "blitz-untested:" + latest,
          tone: "warn",
          label: "Blitz " + latest + " is available (untested)",
          detail:
            s.autoUpdate === false
              ? "This build isn't verified yet. Automatic updates are available on Windows only."
              : "This build isn't verified yet. Update now installs it and tries the patches; if they don't apply, Blitz runs normally without patches.",
          banner: true,
          action: s.autoUpdate === false ? null : "installer",
          hint:
            s.autoUpdate === false
              ? "Open Release notes to install the update manually on this platform."
              : "Blitz auto-update is disabled. The one-click update installs Blitz " +
                latest +
                " and attempts the patches. If any patch fails, Blitz is left on the new build and runs normally without patches. No files are left half-patched.",
        };
      }

      var patchLatest = normalize(s.patchLatest);
      if (patchLatest && cmp(patchLatest, pv) > 0) {
        return {
          key: "patch:" + patchLatest,
          tone: "warn",
          label: "Patch " + patchLatest + " is ready",
          detail:
            s.autoUpdate === false
              ? "A newer blitz-unlock release is available, but automatic updates are available on Windows only."
              : "Update now to install the latest official release. Blitz will close and reopen automatically.",
          banner: true,
          action: s.autoUpdate === false ? null : "installer",
          hint:
            s.autoUpdate === false
              ? "Open Release notes to download and install the release manually on this platform."
              : "The installer updates blitz-unlock and Blitz when needed, then attempts the patches. If they don't apply, Blitz runs normally without patches. Your account and settings are not changed.",
        };
      }

      if (!installedVerified) {
        return {
          key: "untested:" + installed,
          tone: "warn",
          label: "Blitz " + installed + " is untested",
          detail:
            "Patch " +
            pv +
            " was verified on " +
            (supported.length ? supported.join(", ") : "another build") +
            ", not this build. blitz-unlock still attempts the patches.",
          banner: false,
          action: null,
          hint:
            "This build was not verified with patch " +
            pv +
            ". blitz-unlock attempts the patches anyway; if any patch fails, the pristine files are restored and Blitz runs normally without patches. Run blitz status to confirm the current state.",
        };
      }

      return {
        key: "ok",
        tone: "ok",
        label: "You're up to date",
        detail:
          "Patch " + pv + " is verified for Blitz " + installed + ".",
        banner: false,
        action: null,
        hint:
          "You're on the latest verified build. This badge checks again automatically and will offer a one-click update when one is ready.",
      };
    }

    function styleText(el, css) {
      el.style.cssText = css;
      return el;
    }

    function make(tag, css, text) {
      var el = document.createElement(tag);
      if (css) el.style.cssText = css;
      if (text != null) el.textContent = text;
      return el;
    }

    function injectStyles() {
      if (document.getElementById("blitz-unlock-style")) return;
      var style = document.createElement("style");
      style.id = "blitz-unlock-style";
      style.textContent = [
        "#blitz-unlock-icon{-webkit-app-region:no-drag;color:#898d94;transition:background .15s,color .15s}",
        "#blitz-unlock-icon:hover{background:rgba(71,74,82,.5) !important;color:#ebeef0 !important}",
        "#blitz-unlock-icon:focus-visible{outline:2px solid #6f9dff;outline-offset:2px}",
        "#blitz-unlock-banner{-webkit-app-region:no-drag;animation:blitz-unlock-slide .22s ease-out}",
        "#blitz-unlock-banner .bu-action:hover{filter:brightness(1.12)}",
        "#blitz-unlock-banner .bu-close:hover{background:#222936 !important;color:#dfe4ee !important}",
        "#blitz-unlock-panel button:hover{filter:brightness(1.1)}",
        "#blitz-unlock-panel button:focus-visible{outline:2px solid #6f9dff;outline-offset:2px}",
        "#blitz-unlock-panel .bu-primary:disabled{opacity:.65;cursor:default;filter:none}",
        "#blitz-unlock-panel .bu-check{text-decoration:underline;text-underline-offset:2px}",
        "#blitz-unlock-panel .bu-check:hover{color:#a9c4ff !important;filter:none}",
        "#blitz-unlock-panel .bu-check:disabled{color:#6f788a !important;cursor:default;text-decoration:none;filter:none}",
        "@keyframes blitz-unlock-slide{from{transform:translateY(-6px);opacity:0}to{transform:none;opacity:1}}",
        "@keyframes blitz-unlock-pulse{0%,100%{opacity:1}50%{opacity:.45}}",
        ".bu-pulse{animation:blitz-unlock-pulse 1.4s ease-in-out infinite}",
        "@media (max-width:1180px){.bu-banner-detail{display:none}}",
      ].join("\n");
      document.head.appendChild(style);
    }

    function topBarReady() {
      return !!(
        document.querySelector(".app-actions") ||
        document.querySelector(".app-account-btn") ||
        document.querySelector(".app-drag-bar")
      );
    }

    function anchorMetrics() {
      var bannerTop = 81;
      var nav = document.querySelector("header.game-nav");
      if (nav) {
        var nr = nav.getBoundingClientRect();
        if (nr.width > 300 && nr.height > 20) bannerTop = Math.round(nr.bottom);
      }

      // Sit in the header, directly after the Blitz version label. Both the
      // label and the first nav button are measured so the badge follows the
      // real layout at any window width instead of using a guessed offset.
      var version =
        document.querySelector(".app-version") ||
        document.querySelector(".blitz-logo");
      if (version) {
        var r = version.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
          var left = Math.round(r.right + 8);
          var first = document.querySelector(
            ".nav-controls .app-btn, .nav-controls button"
          );
          if (first) {
            var fr = first.getBoundingClientRect();
            if (fr.width > 0) left = Math.min(left, Math.round(fr.left - 30));
          }
          return {
            iconLeft: Math.max(8, left),
            iconTop: Math.max(4, Math.round(r.top + (r.height - 28) / 2)),
            bannerTop: bannerTop,
          };
        }
      }
      return { iconLeft: 140, iconTop: 6, bannerTop: bannerTop };
    }

    function ensureUi() {
      if (!document.body || !topBarReady()) {
        if (ui.icon && ui.icon.parentElement) ui.icon.remove();
        if (ui.banner && ui.banner.parentElement) ui.banner.remove();
        return false;
      }
      injectStyles();

      if (!ui.icon) {
        var icon = make(
          "button",
          "position:fixed;z-index:2147483000;width:28px;height:28px;border-radius:8px;padding:0;display:flex;align-items:center;justify-content:center;cursor:pointer;border:0;background:transparent;box-shadow:none;"
        );
        icon.id = "blitz-unlock-icon";
        icon.type = "button";
        icon.setAttribute("aria-label", "Blitz patch status");
        icon.addEventListener("click", function (e) {
          e.preventDefault();
          e.stopPropagation();
          openPanel();
        });

        // Solid 18 px glyph with the check knocked out, matching Blitz's own
        // filled top-bar icons instead of a bordered floating circle.
        var shield = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        shield.setAttribute("width", "18");
        shield.setAttribute("height", "18");
        shield.setAttribute("viewBox", "0 0 18 18");
        shield.setAttribute("fill", "none");
        shield.setAttribute("aria-hidden", "true");
        shield.innerHTML =
          '<mask id="blitz-unlock-shield-mask">' +
          '<path d="M9 1.9 15.2 4.3v5.3c0 3.4-2.6 5.8-6.2 7.1-3.6-1.3-6.2-3.7-6.2-7.1V4.3L9 1.9Z" fill="#fff"/>' +
          '<path d="M6.2 8.9l1.9 1.9 3.8-3.8" stroke="#000" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>' +
          "</mask>" +
          '<rect width="18" height="18" fill="currentColor" fill-opacity=".8" mask="url(#blitz-unlock-shield-mask)"/>';
        icon.appendChild(shield);

        var dot = make(
          "span",
          "position:absolute;top:2px;right:2px;width:6px;height:6px;border-radius:50%;box-shadow:0 0 0 1.5px #15181e;"
        );
        icon.appendChild(dot);

        document.body.appendChild(icon);
        ui.icon = icon;
        ui.dot = dot;
        ui.shield = shield;
      }

      if (!ui.banner) {
        var banner = make(
          "div",
          "position:fixed;left:0;right:0;z-index:2147482999;display:flex;align-items:center;gap:10px;height:36px;padding:0 14px;background:#12161d;border-top:1px solid #232a36;border-bottom:1px solid #2c3442;box-shadow:0 8px 22px rgba(0,0,0,.28);font:500 12px/1 Inter,system-ui,sans-serif;color:#e8ebf2;"
        );
        banner.id = "blitz-unlock-banner";
        banner.setAttribute("role", "status");

        var bDot = make(
          "span",
          "width:8px;height:8px;border-radius:50%;flex:0 0 auto;"
        );
        var bTitle = make(
          "span",
          "font-weight:700;white-space:nowrap;letter-spacing:-.005em;"
        );
        var bDetail = make(
          "span",
          "color:#9aa3b5;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;"
        );
        bDetail.className = "bu-banner-detail";
        var spacer = make("span", "flex:1 1 auto;");
        var bAction = make(
          "button",
          "height:24px;padding:0 10px;border-radius:6px;border:1px solid #2f6fed;background:#2f6fed;color:#fff;font:600 11px Inter,system-ui,sans-serif;cursor:pointer;flex:0 0 auto;"
        );
        bAction.className = "bu-action";
        bAction.type = "button";
        bAction.textContent = "Details";
        bAction.setAttribute("aria-label", "Open Blitz patch status details");
        bAction.addEventListener("click", openPanel);
        var bClose = make(
          "button",
          "width:24px;height:24px;border-radius:6px;border:1px solid #2a303c;background:transparent;color:#8d96a8;font:400 15px/1 Inter,system-ui,sans-serif;cursor:pointer;flex:0 0 auto;padding:0;"
        );
        bClose.className = "bu-close";
        bClose.type = "button";
        bClose.setAttribute("aria-label", "Dismiss update banner");
        bClose.textContent = "\u00d7";
        bClose.addEventListener("click", function () {
          try {
            localStorage.setItem(BANNER_KEY, statusInfo().key);
          } catch (e) {}
          render();
        });

        banner.appendChild(bDot);
        banner.appendChild(bTitle);
        banner.appendChild(bDetail);
        banner.appendChild(spacer);
        banner.appendChild(bAction);
        banner.appendChild(bClose);
        document.body.appendChild(banner);

        ui.banner = banner;
        ui.bannerDot = bDot;
        ui.bannerTitle = bTitle;
        ui.bannerDetail = bDetail;
        ui.bannerAction = bAction;
        ui.bannerClose = bClose;
      }

      var metrics = anchorMetrics();
      ui.icon.style.left = metrics.iconLeft + "px";
      ui.icon.style.top = metrics.iconTop + "px";
      ui.icon.style.right = "auto";
      ui.banner.style.top = metrics.bannerTop + "px";
      return true;
    }

    function render() {
      if (!ensureUi()) return;
      var info = statusInfo();
      var tone = TONES[info.tone] || TONES.muted;

      // The glyph stays native grey (white on hover); the status dot carries
      // the tone so the header never looks like a third-party overlay.
      ui.dot.style.background = tone.dot;
      ui.dot.className = info.key === "checking" ? "bu-pulse" : "";
      ui.icon.title = info.label + " - " + info.detail;
      ui.icon.setAttribute(
        "aria-label",
        "Blitz patch status: " + info.label + ". " + info.detail
      );

      var dismissed = false;
      try {
        dismissed = localStorage.getItem(BANNER_KEY) === info.key;
      } catch (e) {}

      if (!info.banner || dismissed) {
        ui.banner.style.display = "none";
        return;
      }

      var bannerTone = TONES[info.bannerTone || info.tone] || tone;
      ui.banner.style.display = "flex";
      ui.banner.style.borderTopColor = bannerTone.border;
      ui.banner.style.borderBottomColor = bannerTone.border;
      ui.bannerDot.style.background = bannerTone.dot;
      ui.bannerTitle.style.color = bannerTone.title;
      ui.bannerTitle.textContent = info.label;
      ui.bannerDetail.textContent = info.detail;
    }

    function signalMain(name) {
      var token = window.__blitzUnlockBridgeToken;
      if (!token) return;
      try {
        console.info(name + ":" + token);
      } catch (e) {}
    }

    function setActionStatus(message, color) {
      action.message = message || "";
      action.color = color || "#8d96a8";
      if (!ui.actionStatus) return;
      ui.actionStatus.textContent = action.message;
      ui.actionStatus.style.color = action.color;
    }

    function startInstaller(button) {
      if (!button || button.disabled || action.busy) return;
      action.busy = true;
      button.disabled = true;
      button.textContent = "Updating...";
      setActionStatus("Downloading the verified installer...", "#8d96a8");
      signalMain(INSTALLER_SIGNAL);
    }

    window.addEventListener("blitz-unlock:action-result", function (evt) {
      var detail = (evt && evt.detail) || {};
      var ok = !!detail.ok;
      action.busy = ok;
      if (ui.actionButton) {
        ui.actionButton.disabled = ok;
        ui.actionButton.textContent = ok ? "Updating..." : "Update now";
      }
      setActionStatus(
        detail.message ||
          (ok ? "The installer is starting..." : "The update could not start."),
        ok ? "#8d96a8" : "#ff8a8a"
      );
    });

    function openExternal(value, fallback) {
      var url = safeUrl(value, fallback);
      try {
        window.open(url, "_blank", "noopener,noreferrer");
      } catch (e) {}
    }

    function closePanel() {
      if (!ui.panel) return;
      ui.panel.remove();
      ui.panel = null;
      ui.panelBody = null;
      ui.actionButton = null;
      ui.actionStatus = null;
      document.removeEventListener("keydown", onPanelKey);
      if (ui.lastFocus && ui.lastFocus.focus) {
        try {
          ui.lastFocus.focus();
        } catch (e) {}
      }
      ui.lastFocus = null;
    }

    function onPanelKey(e) {
      if (!ui.panel) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closePanel();
        return;
      }
      if (e.key !== "Tab") return;
      var nodes = ui.panel.querySelectorAll(
        'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
      );
      if (!nodes.length) return;
      var first = nodes[0];
      var last = nodes[nodes.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }

    function openPanel(focusFirst) {
      closePanel();
      var info = statusInfo();
      var tone = TONES[info.tone] || TONES.muted;
      ui.lastFocus = document.activeElement;

      var overlay = make(
        "div",
        "position:fixed;inset:0;z-index:2147483647;background:rgba(4,6,10,.58);backdrop-filter:blur(3px);display:flex;align-items:center;justify-content:center;padding:24px;"
      );
      overlay.id = "blitz-unlock-panel";
      overlay.addEventListener("click", function (e) {
        if (e.target === overlay) closePanel();
      });

      var card = make(
        "div",
        "width:min(440px,100%);max-height:min(620px,90vh);border-radius:16px;border:1px solid #2a2f3a;background:#0f131a;box-shadow:0 26px 80px rgba(0,0,0,.6);color:#e8ebf2;font:400 13px/1.45 Inter,system-ui,sans-serif;overflow:auto;"
      );
      card.setAttribute("role", "dialog");
      card.setAttribute("aria-modal", "true");
      card.setAttribute("aria-label", "Blitz patch status");
      card.addEventListener("click", function (e) {
        e.stopPropagation();
      });

      var head = make(
        "div",
        "display:flex;align-items:flex-start;justify-content:space-between;gap:12px;padding:18px 18px 10px;"
      );
      var titleWrap = make("div");
      titleWrap.appendChild(
        make(
          "div",
          "font-weight:700;font-size:15px;letter-spacing:-.01em;",
          "Blitz patch status"
        )
      );
      var metaRow = make(
        "div",
        "display:flex;align-items:center;gap:8px;margin-top:3px;color:#8d96a8;font-size:12px;"
      );
      metaRow.appendChild(
        make(
          "span",
          null,
          state && state.checking
            ? "Checking now..."
            : "Checked automatically - " + checkedLabel(state && state.checkedAt)
        )
      );
      var checkBtn = make(
        "button",
        "border:0;background:transparent;color:#7ea6ff;font:600 12px Inter,system-ui,sans-serif;padding:0;cursor:pointer;",
        state && state.checking ? "Checking..." : "Check now"
      );
      checkBtn.type = "button";
      checkBtn.className = "bu-check";
      checkBtn.setAttribute("data-bu-focus", "check");
      checkBtn.setAttribute("aria-label", "Check for Blitz and patch updates now");
      if (state && state.checking) checkBtn.disabled = true;
      checkBtn.addEventListener("click", function (event) {
        if (!event || !event.isTrusted) return;
        if (checkBtn.disabled) return;
        checkBtn.disabled = true;
        checkBtn.textContent = "Checking...";
        signalMain(CHECK_SIGNAL);
        setTimeout(function () {
          if (!checkBtn.isConnected) return;
          checkBtn.disabled = false;
          checkBtn.textContent = "Check now";
        }, 15000);
      });
      metaRow.appendChild(checkBtn);
      titleWrap.appendChild(metaRow);
      var close = make(
        "button",
        "border:0;background:transparent;color:#8d96a8;font-size:20px;line-height:1;cursor:pointer;padding:2px 4px;border-radius:6px;",
        "\u00d7"
      );
      close.type = "button";
      close.setAttribute("data-bu-focus", "close");
      close.setAttribute("aria-label", "Close patch status");
      close.addEventListener("click", closePanel);
      head.appendChild(titleWrap);
      head.appendChild(close);

      var body = make("div", "padding:4px 18px 18px;");
      ui.panelBody = body;

      var statusRow = make(
        "div",
        "display:flex;align-items:flex-start;gap:9px;padding:10px 12px;border-radius:10px;border:1px solid " +
          tone.border +
          ";background:" +
          tone.bg +
          ";color:" +
          tone.color +
          ";font-weight:600;"
      );
      var statusDot = make(
        "span",
        "width:8px;height:8px;border-radius:50%;flex:0 0 auto;margin-top:4px;background:" +
          tone.dot +
          ";"
      );
      var statusText = make("span", null, info.detail);
      statusRow.appendChild(statusDot);
      statusRow.appendChild(statusText);
      body.appendChild(statusRow);

      var installed = normalize(state && state.installed) || "unknown";
      var latest = normalize(state && state.latestBlitz) || "unknown";
      var supported = Array.isArray(state && state.supportedVersions)
        ? state.supportedVersions.map(normalize)
        : [];
      var installedVerified =
        installed === "unknown"
          ? "Unknown"
          : supported.indexOf(installed) >= 0
            ? "Yes"
            : "No (attempted anyway)";
      var latestVerified =
        latest === "unknown"
          ? "Unknown"
          : supported.indexOf(latest) >= 0
            ? "Yes"
            : "No (will attempt)";

      var rows = [
        ["Installed Blitz", installed],
        ["Installed Blitz verified", installedVerified],
        ["Latest Blitz", latest],
        ["Patch version", normalize(state && state.patchVersion) || "unknown"],
        ["Latest Blitz verified", latestVerified],
      ];
      var table = make(
        "div",
        "margin-top:14px;border:1px solid #232833;border-radius:10px;overflow:hidden;"
      );
      rows.forEach(function (row, i) {
        var line = make(
          "div",
          "display:flex;justify-content:space-between;gap:16px;padding:9px 12px;" +
            (i ? "border-top:1px solid #1d222b;" : "")
        );
        line.appendChild(make("span", "color:#8d96a8;", row[0]));
        line.appendChild(
          make("span", "font-weight:600;color:#dfe4ee;", row[1])
        );
        table.appendChild(line);
      });
      body.appendChild(table);

      body.appendChild(
        make(
          "div",
          "margin-top:13px;color:#9aa3b5;font-size:12px;",
          info.hint || info.detail
        )
      );

      var actions = make(
        "div",
        "display:flex;gap:8px;flex-wrap:wrap;margin-top:14px;"
      );

      if (info.action === "installer") {
        var updateBtn = make(
          "button",
          "flex:1 1 180px;height:36px;border-radius:8px;border:1px solid #2f6fed;background:#2f6fed;color:#fff;font:700 12px Inter,system-ui,sans-serif;cursor:pointer;",
          action.busy ? "Updating..." : "Update now"
        );
        updateBtn.type = "button";
        updateBtn.className = "bu-primary";
        updateBtn.setAttribute("data-bu-focus", "update");
        updateBtn.disabled = action.busy;
        updateBtn.setAttribute(
          "aria-label",
          "Download the official installer and update Blitz now"
        );
        updateBtn.addEventListener("click", function (event) {
          if (!event || !event.isTrusted) return;
          startInstaller(updateBtn);
        });
        actions.appendChild(updateBtn);
        ui.actionButton = updateBtn;
      }

      var ghBtn = make(
        "button",
        "flex:1 1 130px;height:36px;border-radius:8px;border:1px solid #2a303c;background:#1a1f28;color:#dfe4ee;font:600 12px Inter,system-ui,sans-serif;cursor:pointer;",
        "Release notes"
      );
      ghBtn.type = "button";
      ghBtn.setAttribute("data-bu-focus", "release");
      ghBtn.addEventListener("click", function (event) {
        if (!event || !event.isTrusted) return;
        openExternal(state && state.releaseUrl, REPO_RELEASE_URL);
      });
      actions.appendChild(ghBtn);
      body.appendChild(actions);

      if (info.action === "installer") {
        ui.actionStatus = make(
          "div",
          "margin-top:9px;color:" +
            (action.color || "#8d96a8") +
            ";font-size:11px;line-height:1.45;",
          action.message || DEFAULT_ACTION_MESSAGE
        );
        ui.actionStatus.setAttribute("aria-live", "polite");
        body.appendChild(ui.actionStatus);
      }

      if (info.action === "installer") {
        body.appendChild(
          make(
            "div",
            "margin-top:12px;color:#6f788a;font-size:11px;",
            "Update now downloads the official installer, verifies its SHA-256 checksum, then runs it. Blitz auto-update stays disabled."
          )
        );
      }

      card.appendChild(head);
      card.appendChild(body);
      overlay.appendChild(card);
      document.body.appendChild(overlay);
      ui.panel = overlay;
      document.addEventListener("keydown", onPanelKey);
      if (focusFirst !== false) {
        try {
          close.focus();
        } catch (e) {}
      }
    }

    function renderPanel() {
      if (!ui.panel || !ui.panelBody) return;
      var active = document.activeElement;
      var hadFocus = !!(
        active &&
        ui.panel.contains(active) &&
        active.getAttribute
      );
      var focusName = hadFocus ? active.getAttribute("data-bu-focus") || "" : "";
      var scroll = ui.panelBody.parentElement
        ? ui.panelBody.parentElement.scrollTop
        : 0;
      var wasOpen = !!ui.panel;
      closePanel();
      if (wasOpen) openPanel(false);
      if (ui.panelBody && ui.panelBody.parentElement) {
        ui.panelBody.parentElement.scrollTop = scroll;
      }
      if (hadFocus && ui.panel) {
        var target = focusName
          ? ui.panel.querySelector('[data-bu-focus="' + focusName + '"]')
          : null;
        if (!target) {
          target = ui.panel.querySelector('[data-bu-focus="close"]');
        }
        try {
          if (target) target.focus();
        } catch (e) {}
      }
    }

    function boot() {
      ensureUi();
      render();
      var fast = 0;
      var timer = setInterval(function () {
        fast += 1;
        ensureUi();
        render();
        if (fast > 20) {
          clearInterval(timer);
          setInterval(function () {
            ensureUi();
            render();
          }, 5000);
        }
      }, 1000);

      window.addEventListener("blitz-unlock:update", function (evt) {
        state =
          (evt && evt.detail) || window.__blitzUnlockUpdate || state || null;
        if (state && state.installing) {
          action.busy = true;
          if (!action.message) {
            action.message =
              "The installer is running in a terminal window. Blitz will restart when it finishes.";
          }
        }
        if (ui.panel) renderPanel();
        else render();
      });

      window.addEventListener("resize", function () {
        if (ensureUi()) render();
      });

      window.__blitzUnlockBadgeState = function () {
        return { state: state, status: statusInfo() };
      };
    }

    // Small read-only hook for the renderer tests; it does not expose actions.
    window.__blitzUnlockBadgeStatus = statusInfo;

    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", boot, { once: true });
    } else {
      boot();
    }
  } catch (e) {
    // The badge must never break the app.
  }
})();
