"""One headless crawl4ai crawler for a whole run.

Every browser a RUN starts comes from here, and it is always headless: the
pages being crawled never appear on screen (spec G1). The user agent is a
normal desktop Chrome one, never ``HeadlessChrome``. The one visible
browser in the app is the user-initiated sign-in window, which lives in
engine/signin.py; when a run reuses a signed-in profile, the directory is
exclusively locked here before Chromium opens and held through closure.
"""

import asyncio
import dataclasses
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig

from analyzer.crawl import PageResult, to_page_result
from engine import site_profile
from engine.reader import has_model_video_grid, is_model_video_listing, next_page_js
from engine.signin import SIGN_IN_WALL_MESSAGE, SignInWallError

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

_LISTING = "listing"
_DETAIL = "detail"
_PAGE_TIMEOUT_MS = 60000
_CLICK_WAIT_MS = 15000


_STRUCTURAL_BLOCK = "Blocked by anti-bot protection: Structural"
_PROBE_EVAL_TIMEOUT_S = 10.0

# Rendered visibility + safe same-origin target predicate, evaluated only on
# the retained listing page after the probe's final render. Returns a plain
# object with visible_logout or logout_control plus location.href; no page
# text, HTML or URL ever leaves the browser.
_LOGOUT_PROBE_JS = r"""
(expectedOrigin) => {
  const MAX_CONTROLS = 4000;
  const MAX_ID_ELEMENTS = 5000;
  const MAX_DISCLOSURE_CANDIDATES = 40;
  const MAX_DISCLOSURE_NODES = 80;
  const MAX_DISCLOSURE_DEPTH = 4;
  const normalize = (text) => {
    let s = String(text || "").normalize("NFKC").toLowerCase();
    s = s.replace(/[_\-\u2010-\u2015]+/g, " ");
    s = s.replace(/\s+/g, " ").trim();
    s = s.replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, "");
    return s;
  };
  const LOGOUT_LABELS = new Set([
    "log out", "logout", "log off", "logoff",
    "sign out", "signout", "sign off", "signoff"
  ]);
  const LOGIN_LABELS = new Set(["sign in", "signin", "log in", "login"]);
  const ACCOUNT_LABELS = new Set([
    "account", "my account", "account menu", "profile"
  ]);
  const noEvidence = () => ({visible_logout: false, url: location.href});
  const rectHasArea = (r) => r && r.right > r.left && r.bottom > r.top;
  const clipsOverflow = (style) => {
    const values = [style.overflow, style.overflowX, style.overflowY];
    return values.some((value) =>
      ["hidden", "clip", "scroll", "auto"].includes(value || ""));
  };
  const transformHides = (style) => {
    const scale = style.scale || "";
    if (scale && scale !== "none"
        && scale.trim().split(/\s+/).some((part) => parseFloat(part) === 0)) {
      return true;
    }
    const text = style.transform || "";
    if (!text || text === "none") return false;
    const match2 = /^matrix\(([^)]+)\)$/i.exec(text);
    if (match2) {
      const v = match2[1].split(",").map(Number);
      if (v.length === 6 && v.every(Number.isFinite)) {
        if (Math.abs(v[0]) < 1e-6 && Math.abs(v[1]) < 1e-6) return true;
        if (Math.abs(v[2]) < 1e-6 && Math.abs(v[3]) < 1e-6) return true;
      }
    }
    const match3 = /^matrix3d\(([^)]+)\)$/i.exec(text);
    if (match3) {
      const v = match3[1].split(",").map(Number);
      if (v.length === 16 && v.every(Number.isFinite)) {
        if (Math.abs(v[0]) < 1e-6 && Math.abs(v[1]) < 1e-6) return true;
        if (Math.abs(v[4]) < 1e-6 && Math.abs(v[5]) < 1e-6) return true;
      }
    }
    const scaleRe = /scale(?:3d|x|y|z)?\(([^)]*)\)/gi;
    let match;
    while ((match = scaleRe.exec(text))) {
      if (match[1].split(",").some((part) => parseFloat(part) === 0)) {
        return true;
      }
    }
    return false;
  };
  const filterHides = (style) => {
    const text = style.filter || "";
    if (!text || text === "none") return false;
    const re = /(?:opacity|brightness)\(\s*([+-]?(?:\d+\.?\d*|\.\d+))%?\s*\)/gi;
    let match;
    while ((match = re.exec(text))) {
      if (parseFloat(match[1]) <= 0) return true;
    }
    return false;
  };
  const otherStyleHidden = (style, checkOverflow) => {
    if (!style) return true;
    if (style.visibility === "hidden" || style.visibility === "collapse") return true;
    if (style.contentVisibility === "hidden") return true;
    if (parseFloat(style.opacity) === 0) return true;
    if (style.clip && style.clip !== "auto") return true;
    if (style.clipPath && style.clipPath !== "none") return true;
    if (checkOverflow && clipsOverflow(style)) return true;
    if (transformHides(style) || filterHides(style)) return true;
    return false;
  };
  const styleHidden = (style, checkOverflow) => {
    if (!style) return true;
    return style.display === "none" || otherStyleHidden(style, checkOverflow);
  };
  const typedTransformHides = (el) => {
    if (!el || typeof el.computedStyleMap !== "function") return false;
    try {
      const value = el.computedStyleMap().get("transform");
      const text = value ? String(value) : "";
      return text !== "none" && transformHides({transform: text});
    } catch (e) {
      return false;
    }
  };
  const inlineConceals = (el) => {
    const style = el && el.style;
    if (!style) return false;
    return transformHides({
      transform: style.transform || "",
      scale: style.scale || ""
    }) || filterHides({filter: style.filter || ""})
      || typedTransformHides(el);
  };
  const resolveTarget = (raw) => {
    if (raw === null || raw === undefined) return false;
    const text = String(raw).trim();
    if (!text || text.startsWith("#")) return false;
    try {
      const url = new URL(text, document.baseURI);
      if (url.protocol !== "http:" && url.protocol !== "https:") return false;
      if (url.username || url.password) return false;
      if (url.origin !== expectedOrigin) return false;
      return true;
    } catch (e) {
      return false;
    }
  };
  const labelledByLabel = (el) => {
    const labelledBy = (el.getAttribute("aria-labelledby") || "").trim();
    if (!labelledBy) return null;
    const parts = labelledBy.split(/\s+/).map((id) => {
      const ref = document.getElementById(id);
      if (!ref) return "";
      return (ref.innerText !== undefined ? ref.innerText : ref.textContent) || "";
    }).filter((part) => part.trim()).join(" ");
    return normalize(parts);
  };
  const labelStyleHidden = (el) => {
    const style = window.getComputedStyle(el);
    return styleHidden(style, false);
  };
  const hidesSubtree = (el, strict) => {
    const tag = el.tagName.toLowerCase();
    if (["template", "noscript", "script", "style"].includes(tag)) return true;
    if (el.hidden) return true;
    if (el.hasAttribute("inert")) return true;
    if (el.getAttribute("aria-hidden") === "true") return true;
    return styleHidden(window.getComputedStyle(el), strict);
  };
  const contentText = (root, strict) => {
    let out = "";
    let bad = false;
    const walk = (node) => {
      if (bad) return;
      if (node.nodeType === 3) {
        out += node.nodeValue || "";
        return;
      }
      if (node.nodeType !== 1) return;
      const tag = node.tagName.toLowerCase();
      if (["template", "noscript", "script", "style"].includes(tag)) {
        if (strict && (node.textContent || "").trim()) bad = true;
        return;
      }
      if (tag === "img") {
        const alt = node.getAttribute("alt") || "";
        if (node.hidden || node.hasAttribute("inert")
            || node.getAttribute("aria-hidden") === "true"
            || labelStyleHidden(node)) {
          if (strict && alt.trim()) bad = true;
          return;
        }
        if (alt.trim()) out += " " + alt + " ";
        return;
      }
      if (tag === "svg") {
        let name = "";
        if (!node.hidden && !node.hasAttribute("inert")
            && node.getAttribute("aria-hidden") !== "true"
            && !labelStyleHidden(node)) {
          name = node.getAttribute("aria-label") || "";
          if (!name.trim()) {
            const title = node.querySelector("title");
            name = title ? title.textContent || "" : "";
          }
        }
        if (!name.trim()) {
          if (strict && (node.textContent || "").trim()) bad = true;
          return;
        }
        out += " " + name + " ";
        return;
      }
      if (hidesSubtree(node, strict)) {
        if (strict && (node.textContent || "").trim()) bad = true;
        return;
      }
      for (const child of node.childNodes) walk(child);
    };
    for (const child of root.childNodes) walk(child);
    return bad ? null : out;
  };
  const accessibleLabel = (el, strict) => {
    const by = labelledByLabel(el);
    if (by !== null) return by;
    const aria = el.getAttribute("aria-label");
    if (aria !== null && aria.trim()) return normalize(aria);
    if (el.tagName.toLowerCase() === "input") {
      const type = (el.getAttribute("type") || "").trim().toLowerCase();
      let value = el.getAttribute("value") || "";
      if (type === "image") value = el.getAttribute("alt") || value;
      if (value.trim() || strict) {
        return value.trim() ? normalize(value) : "";
      }
    }
    const text = contentText(el, strict);
    if (text === null) return null;
    const label = normalize(text);
    if (label) return label;
    const title = el.getAttribute("title");
    if (title !== null && title.trim()) return normalize(title);
    return "";
  };
  const closedDetailsHides = (details, el) => {
    if (details.open) return false;
    const summary = Array.from(details.children).find(
      (child) => child.tagName.toLowerCase() === "summary");
    return !summary || !summary.contains(el);
  };
  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    if (el.closest && el.closest("template, noscript")) return false;
    let node = el;
    let visibleRect = null;
    while (node && node.nodeType === 1) {
      if (node !== el && node.tagName.toLowerCase() === "details"
          && closedDetailsHides(node, el)) return false;
      if (node.hidden) return false;
      if (node.hasAttribute("inert")) return false;
      if (node.getAttribute("aria-hidden") === "true") return false;
      const style = window.getComputedStyle(node);
      if (styleHidden(style, false)) return false;
      if (node === el) {
        visibleRect = el.getBoundingClientRect();
        if (!rectHasArea(visibleRect)) return false;
      } else {
        const ox = style.overflowX || style.overflow || "";
        const oy = style.overflowY || style.overflow || "";
        const clipsX = ["hidden", "clip", "scroll", "auto"].includes(ox);
        const clipsY = ["hidden", "clip", "scroll", "auto"].includes(oy);
        if (clipsX || clipsY) {
          const nr = node.getBoundingClientRect();
          if (clipsX) {
            visibleRect = {
              left: Math.max(visibleRect.left, nr.left),
              right: Math.min(visibleRect.right, nr.right),
              top: visibleRect.top, bottom: visibleRect.bottom
            };
          }
          if (clipsY) {
            visibleRect = {
              left: visibleRect.left, right: visibleRect.right,
              top: Math.max(visibleRect.top, nr.top),
              bottom: Math.min(visibleRect.bottom, nr.bottom)
            };
          }
          if (!rectHasArea(visibleRect)) return false;
        }
      }
      node = node.parentElement;
    }
    if (el.getClientRects().length === 0) return false;
    return true;
  };
  const isEnabled = (el) => {
    if (!el || !el.isConnected) return false;
    if (el.disabled) return false;
    if (el.getAttribute("aria-disabled") === "true") return false;
    try { if (el.matches(":disabled")) return false; } catch (e) {}
    let node = el.parentElement;
    while (node && node.nodeType === 1) {
      if (node.disabled === true) return false;
      if (node.getAttribute("aria-disabled") === "true") return false;
      if (node.tagName.toLowerCase() === "fieldset"
          && node.hasAttribute("disabled")) return false;
      node = node.parentElement;
    }
    return true;
  };
  const controlKind = (el, strict) => {
    const tag = el.tagName.toLowerCase();
    if (tag === "a") return el.hasAttribute("href") ? "link" : "";
    if (tag === "button") {
      const type = strict
        ? (el.getAttribute("type") || "submit").trim().toLowerCase()
        : (el.type || "submit").toLowerCase();
      if (type === "submit" || (!strict && type === "button")) {
        return strict ? "submit" : "button";
      }
      return "";
    }
    if (tag === "input") {
      const type = strict
        ? (el.getAttribute("type") || "").trim().toLowerCase()
        : (el.type || "").toLowerCase();
      if (type === "submit" || (!strict && (type === "button" || type === "image"))) {
        return strict ? "submit" : type;
      }
      return "";
    }
    return "";
  };
  const targetValid = (el, strict) => {
    const tag = el.tagName.toLowerCase();
    if (tag === "a") {
      return el.hasAttribute("href")
        && resolveTarget(el.getAttribute("href")) === true;
    }
    const form = el.form || null;
    if (!strict) {
      if (el.hasAttribute("formaction")) {
        return resolveTarget(el.getAttribute("formaction")) === true;
      }
      if (form && form.hasAttribute("action")) {
        return resolveTarget(form.getAttribute("action")) === true;
      }
      return true;
    }
    if (!form || !form.isConnected
        || (form.closest && form.closest("template, noscript"))
        || form.hidden || form.hasAttribute("inert")
        || form.getAttribute("aria-hidden") === "true"
        || styleHidden(window.getComputedStyle(form), false)) return false;
    let raw = null;
    if (el.hasAttribute("formmethod")) raw = el.getAttribute("formmethod");
    else if (form.hasAttribute("method")) raw = form.getAttribute("method");
    if (raw !== null && raw.trim().toLowerCase() === "dialog") return false;
    if (el.hasAttribute("formaction")) raw = el.getAttribute("formaction");
    else if (form.hasAttribute("action")) raw = form.getAttribute("action");
    else return false;
    return resolveTarget(raw) === true;
  };
  const unsafeCommon = (el) => {
    const tag = el.tagName.toLowerCase();
    if (["template", "noscript", "script", "style"].includes(tag)) return true;
    return el.hidden || el.hasAttribute("inert")
      || el.getAttribute("aria-hidden") === "true"
      || el.hasAttribute("popover");
  };
  const hasConcealment = (el) => {
    if (!el || el.nodeType !== 1 || !el.isConnected) return true;
    return unsafeCommon(el) || inlineConceals(el)
      || styleHidden(window.getComputedStyle(el), true);
  };
  const panelSafeCollapsed = (panel) => {
    if (!panel || !panel.isConnected) return false;
    const tag = panel.tagName.toLowerCase();
    if (["template", "noscript", "script", "style"].includes(tag)
        || panel.hasAttribute("inert")
        || panel.getAttribute("aria-hidden") === "true"
        || panel.hasAttribute("popover")) return false;
    const style = window.getComputedStyle(panel);
    return !inlineConceals(panel) && !!style && style.display === "none"
      && !otherStyleHidden(style, true);
  };
  const containerTags = new Set(["div", "ul", "ol", "li", "form"]);
  const rootTags = new Set(["div", "nav", "section", "ul", "ol", "form", "menu"]);
  const subtreeNodeUnsafe = (el) => {
    if (unsafeCommon(el) || el.hasAttribute("aria-expanded")
        || el.hasAttribute("aria-controls")
        || el.hasAttribute("aria-haspopup")) return true;
    return inlineConceals(el) || styleHidden(window.getComputedStyle(el), true);
  };
  const panelSubtreeHasLogout = (panel, rootChildren, insideFormStart) => {
    let nodes = 0;
    let found = false;
    let bad = false;
    const walk = (el, depth, insideForm, insideAction) => {
      if (bad) return;
      if (depth > MAX_DISCLOSURE_DEPTH) { bad = true; return; }
      nodes += 1;
      if (nodes > MAX_DISCLOSURE_NODES) { bad = true; return; }
      const tag = el.tagName.toLowerCase();
      if (insideAction) {
        if (["template", "noscript", "script", "style", "details", "summary",
             "dialog", "iframe", "object", "embed", "a", "button", "input",
             "select", "textarea", "form"].includes(tag)) {
          bad = true; return;
        }
        if (tag === "img" || tag === "svg") {
          if (subtreeNodeUnsafe(el) || labelStyleHidden(el)) bad = true;
          return;
        }
        if (subtreeNodeUnsafe(el)) { bad = true; return; }
        for (const child of el.children) walk(child, depth + 1, insideForm, true);
        return;
      }
      if (tag === "input" && insideForm
          && (el.getAttribute("type") || "").trim().toLowerCase() === "hidden") {
        return;
      }
      if (["template", "noscript", "script", "style", "details", "summary",
           "dialog", "iframe", "object", "embed"].includes(tag)) {
        bad = true; return;
      }
      if (subtreeNodeUnsafe(el)
          || el.disabled === true || el.getAttribute("aria-disabled") === "true"
          || !isEnabled(el)) {
        bad = true; return;
      }
      if (tag === "a" || tag === "button" || tag === "input") {
        const label = accessibleLabel(el, true);
        if (label === null || LOGIN_LABELS.has(label)) { bad = true; return; }
        if (LOGOUT_LABELS.has(label)
            && (!controlKind(el, true) || !targetValid(el, true))) {
          bad = true; return;
        }
        if (LOGOUT_LABELS.has(label)) found = true;
        for (const child of el.children) walk(child, depth + 1, insideForm, true);
        return;
      }
      if (!containerTags.has(tag)) { bad = true; return; }
      for (const child of el.children) {
        walk(child, depth + 1, insideForm || tag === "form", false);
      }
    };
    for (const child of rootChildren) {
      if (child.parentElement !== panel) continue;
      walk(child, 1, insideFormStart, false);
    }
    return !bad && found;
  };
  const checkCollapsedDisclosure = (panel) => {
    if (!panel || !panel.isConnected) return false;
    if (panel.ownerDocument !== document) return false;
    if (!panelSafeCollapsed(panel)) return false;
    const rootTag = panel.tagName.toLowerCase();
    if (!rootTags.has(rootTag)) return false;
    if (panel.hasAttribute("aria-expanded")
        || panel.hasAttribute("aria-controls")
        || panel.hasAttribute("aria-haspopup")
        || panel.hasAttribute("popover")) return false;
    let ancestor = panel.parentElement;
    while (ancestor) {
      if (ancestor.tagName.toLowerCase() === "details"
          && closedDetailsHides(ancestor, panel)) return false;
      if (hasConcealment(ancestor)) return false;
      ancestor = ancestor.parentElement;
    }
    return panelSubtreeHasLogout(
      panel, Array.from(panel.children), rootTag === "form");
  };
  const all = document.querySelectorAll("a, button, input");
  if (all.length > MAX_CONTROLS) return noEvidence();
  let loginConflict = false;
  let visibleLogout = false;
  const accountTriggers = [];
  for (const el of all) {
    if (!isVisible(el) || !isEnabled(el)) continue;
    const kind = controlKind(el, false);
    if (!kind) continue;
    const tag = el.tagName.toLowerCase();
    const label = accessibleLabel(el, false);
    if (LOGIN_LABELS.has(label)) { loginConflict = true; continue; }
    if (LOGOUT_LABELS.has(label)) {
      if (kind !== "image" && targetValid(el, false)) visibleLogout = true;
      continue;
    }
    if (tag !== "button") continue;
    if ((el.getAttribute("type") || "").trim().toLowerCase() !== "button"
        || (el.getAttribute("aria-expanded") || "").trim().toLowerCase() !== "false") {
      continue;
    }
    const controls = (el.getAttribute("aria-controls") || "").trim();
    if (!controls || /\s/.test(controls)) continue;
    const accountLabel = accessibleLabel(el, true);
    if (accountLabel === null || !ACCOUNT_LABELS.has(accountLabel)) continue;
    if (accountTriggers.length >= MAX_DISCLOSURE_CANDIDATES) {
      return noEvidence();
    }
    accountTriggers.push(el);
  }
  if (loginConflict) return noEvidence();
  if (visibleLogout) return {visible_logout: true, url: location.href};
  let idElements = null;
  let idScanOverflow = false;
  const uniqueIdPanel = (id) => {
    if (idElements === null) {
      const found = document.querySelectorAll("[id]");
      if (found.length > MAX_ID_ELEMENTS) {
        idScanOverflow = true;
        idElements = [];
        return null;
      }
      idElements = found;
    }
    let match = null;
    let count = 0;
    for (const node of idElements) {
      if (node.getAttribute("id") === id) {
        count += 1;
        match = node;
        if (count > 1) return null;
      }
    }
    return count === 1 ? match : null;
  };
  for (const trigger of accountTriggers) {
    const controls = (trigger.getAttribute("aria-controls") || "").trim();
    const panel = uniqueIdPanel(controls);
    if (idScanOverflow) break;
    if (!panel) continue;
    if (panel === trigger || trigger.contains(panel) || panel.contains(trigger)) {
      continue;
    }
    if (checkCollapsedDisclosure(panel)) {
      return {logout_control: true, url: location.href};
    }
  }
  if (idScanOverflow) return noEvidence();
  let qualifiedDetails = 0;
  for (const details of document.querySelectorAll("details")) {
    if (!details.isConnected || details.open) continue;
    const directChildren = Array.from(details.children);
    const summaries = directChildren.filter((child) =>
      child.tagName.toLowerCase() === "summary");
    if (summaries.length !== 1 || directChildren[0] !== summaries[0]) continue;
    const summary = summaries[0];
    if (!isVisible(details) || !isVisible(summary)) continue;
    if (!isEnabled(summary)) continue;
    if (summary.hasAttribute("aria-controls")
        || summary.hasAttribute("aria-expanded")
        || summary.hasAttribute("popover")) continue;
    const label = accessibleLabel(summary, true);
    if (label === null || !ACCOUNT_LABELS.has(label)) continue;
    if (details.hasAttribute("aria-expanded")
        || details.hasAttribute("aria-controls")
        || details.hasAttribute("aria-hidden")
        || details.hasAttribute("inert")
        || details.hasAttribute("popover")) continue;
    qualifiedDetails += 1;
    if (qualifiedDetails > MAX_DISCLOSURE_CANDIDATES) return noEvidence();
    const content = directChildren.filter((child) => child !== summary);
    if (panelSubtreeHasLogout(details, content, false)) {
      return {logout_control: true, url: location.href};
    }
  }
  // Final corroborated fallback: a collapsed semantic header/nav logout link
  // with an explicit same-origin logout action, plus one visible watched
  // badge owned by a recognized listing card whose detail links identify one
  // same-origin /view_video.php video. Neither signal alone is enough.
  const MAX_FALLBACK_BADGES = 1000;
  const MAX_FALLBACK_WORK = 8000;
  let fallbackWork = 0;
  const spendFallbackWork = (amount = 1) => {
    fallbackWork += amount;
    return fallbackWork <= MAX_FALLBACK_WORK;
  };
  const FALLBACK_LOGOUT_TOKENS = new Set([
    "logout", "log-out", "log_out", "logoff", "log-off", "log_off",
    "signout", "sign-out", "sign_out", "signoff", "sign-off", "sign_off"
  ]);
  const FALLBACK_SCRIPT_EXTENSIONS = new Set([
    "php", "php5", "phtml", "asp", "aspx", "jsp", "jspx",
    "cgi", "pl", "py", "do", "action", "html", "htm", "shtml"
  ]);
  const FALLBACK_REDIRECT_KEY = /^(?:redirect.*|return.*|next.*|url|uri|dest.*|target|continue|goto|to|r|ref.*|back.*|forward.*|callback.*)$/;
  const FALLBACK_LANDMARK =
    'header, nav, [role~="banner" i], [role~="navigation" i]';
  const FALLBACK_CARD =
    "li[data-video-vkey], li.pcVideoListItem, li.videoBox";
  const logoutValue = (value) =>
    typeof value === "string" && FALLBACK_LOGOUT_TOKENS.has(value.toLowerCase());
  const logoutSegment = (segment) => {
    if (typeof segment !== "string" || !segment) return false;
    const dot = segment.lastIndexOf(".");
    if (dot < 0) return logoutValue(segment);
    return FALLBACK_SCRIPT_EXTENSIONS.has(segment.slice(dot + 1).toLowerCase())
      && logoutValue(segment.slice(0, dot));
  };
  const explicitLogoutTarget = (raw) => {
    if (!resolveTarget(raw)) return false;
    const text = String(raw).trim();
    if (!text || text.includes("#") || text.includes("\\")) return false;
    if (/^[a-z][a-z0-9+.-]*:\/\/[^/?#]*@/i.test(text)) return false;
    try {
      const url = new URL(text, document.baseURI);
      if (url.origin !== expectedOrigin || url.hash) return false;
      const path = url.pathname;
      if (path.includes("%") || path.includes("\\") || path.includes("//")) {
        return false;
      }
      let pathOk = false;
      if (path.startsWith("/")) {
        let trimmed = path;
        if (trimmed.endsWith("/")) trimmed = trimmed.slice(0, -1);
        const parts = trimmed.split("/").slice(1);
        if (parts.length && parts.every((part) => !!part)) {
          pathOk = logoutSegment(parts[parts.length - 1]);
        }
      }
      const params = new URLSearchParams(url.search);
      let actionCount = 0;
      let explicitAction = false;
      for (const [key, value] of params.entries()) {
        const lowerKey = key.toLowerCase();
        const normalizedKey = lowerKey.replace(/[^a-z0-9]/g, "");
        if (FALLBACK_REDIRECT_KEY.test(normalizedKey)) return false;
        if (lowerKey === "action") {
          actionCount += 1;
          if (!logoutValue(value)) return false;
          if (key === "action") explicitAction = true;
        }
      }
      if (actionCount > 1) return false;
      if (pathOk) return true;
      return explicitAction;
    } catch (e) {
      return false;
    }
  };
  let hiddenLogout = false;
  let hiddenLogoutConflict = false;
  for (const el of all) {
    if (!spendFallbackWork()) return noEvidence();
    if (!el || el.nodeType !== 1 || el.tagName.toLowerCase() !== "a") continue;
    if (isVisible(el)) continue;
    const landmark = el.closest(FALLBACK_LANDMARK);
    if (!landmark) continue;
    const label = accessibleLabel(el, true);
    if (label === null || !LOGOUT_LABELS.has(label)) continue;
    const valid = el.isConnected && el.ownerDocument === document
      && landmark.isConnected && isVisible(landmark)
      && isEnabled(el) && !el.hasAttribute("disabled")
      && !el.closest("template, noscript, script, style, [inert]")
      && el.hasAttribute("href")
      && explicitLogoutTarget(el.getAttribute("href"));
    if (!valid || hiddenLogout) {
      hiddenLogoutConflict = true;
      continue;
    }
    hiddenLogout = true;
  }
  if (!hiddenLogout || hiddenLogoutConflict) return noEvidence();
  const fallbackDetail = (raw) => {
    const text = String(raw || "").trim();
    if (!text) return undefined;
    let url;
    try {
      url = new URL(text, document.baseURI);
    } catch (e) {
      return text.toLowerCase().includes("view_video.php") ? null : undefined;
    }
    if (url.pathname !== "/view_video.php") return undefined;
    if (!resolveTarget(raw)) return null;
    if (url.origin !== expectedOrigin) return null;
    const viewkeys = new Set();
    for (const [key, value] of new URLSearchParams(url.search).entries()) {
      if (key !== "viewkey") continue;
      const trimmed = value.trim();
      if (!trimmed) return null;
      viewkeys.add(trimmed);
    }
    if (viewkeys.size !== 1) return null;
    const clean = new URL(url.href);
    clean.hash = "";
    return {identity: clean.href, key: Array.from(viewkeys)[0]};
  };
  const watchedCardValid = (badge) => {
    const card = badge.closest(FALLBACK_CARD);
    if (!card || !card.isConnected || card.ownerDocument !== document) {
      return false;
    }
    if (card.parentElement && card.parentElement.closest(FALLBACK_CARD)) {
      return false;
    }
    if (card.querySelector(FALLBACK_CARD)) return false;
    let cardKey = "";
    if (card.hasAttribute("data-video-vkey")) {
      cardKey = (card.getAttribute("data-video-vkey") || "").trim();
      if (!cardKey) return false;
    }
    const keyed = card.querySelectorAll("[data-video-vkey]");
    if (keyed.length > MAX_FALLBACK_WORK) return null;
    for (const node of keyed) {
      if (!spendFallbackWork()) return null;
      const value = (node.getAttribute("data-video-vkey") || "").trim();
      if (!cardKey || !value || value !== cardKey) return false;
    }
    const anchors = card.querySelectorAll("a[href]");
    if (anchors.length > MAX_FALLBACK_WORK) return null;
    const identities = new Set();
    for (const anchor of anchors) {
      if (!spendFallbackWork()) return null;
      if (anchor.closest(FALLBACK_CARD) !== card) return false;
      const detail = fallbackDetail(anchor.getAttribute("href"));
      if (detail === null) return false;
      if (!detail) continue;
      if (cardKey && detail.key !== cardKey) return false;
      identities.add(detail.identity);
      if (identities.size > 1) return false;
    }
    return identities.size === 1;
  };
  const fallbackBadges = document.querySelectorAll(
    ".watchedVideoText, .watchedVideo");
  if (fallbackBadges.length > MAX_FALLBACK_BADGES) return noEvidence();
  let fallbackWatched = false;
  for (const badge of fallbackBadges) {
    if (!spendFallbackWork()) return noEvidence();
    if (!isVisible(badge) || !badge.closest(FALLBACK_CARD)) continue;
    const valid = watchedCardValid(badge);
    if (valid === null) return noEvidence();
    if (valid) fallbackWatched = true;
  }
  if (!fallbackWatched) return noEvidence();
  return {logout_control: true, url: location.href};
}
"""


@dataclasses.dataclass
class SignInProbeResult:
    """Tri-state result of the bounded rendered saved-sign-in probe."""

    status: str
    page: Optional[PageResult] = None


def _accept_small_pages(result):
    """Undo crawl4ai's "too little text" block verdict on a page that loaded.

    crawl4ai marks any small page (few words, no <article>) as blocked, which
    would fail player-only video pages and short listings. Real blocks (a 4xx
    status, a challenge page) keep failing.
    """
    status = getattr(result, "status_code", None) or 0
    if (not result.success and result.html and 200 <= status < 300
            and (result.error_message or "").startswith(_STRUCTURAL_BLOCK)):
        result.success = True
        result.error_message = ""
    return result


def _links_to(page: PageResult, url: str) -> bool:
    """True when the rendered page still has a link to ``url``."""
    soup = BeautifulSoup(page.raw_html or page.html or "", "html.parser")
    for hidden in soup.find_all(["template", "noscript"]):
        hidden.decompose()
    return any(urljoin(page.url, a["href"]) == url for a in soup.find_all("a", href=True))


def build_browser_config(config: dict, url: str = "") -> BrowserConfig:
    """Headless Chromium with a desktop UA; one profile dir for the run.

    A signed run (the URL's origin is in the enabled ``signin_origins``
    list, via the explicit ``url`` or the private runtime origin on the
    snapshot) always uses the origin's dedicated app profile and overrides
    the legacy shared dir for that run only. Public runs keep today's
    defaults: the legacy ``chrome_user_data_dir`` when one is configured,
    else a throwaway profile. Headless stays unconditional (spec G1).
    """
    kwargs = dict(headless=True, user_agent=DESKTOP_UA, verbose=False)
    dedicated = site_profile.resolve_signed_origin(config, url)
    if dedicated:
        kwargs.update(
            use_persistent_context=True,
            user_data_dir=str(site_profile.profile_dir(dedicated)))
        return BrowserConfig(**kwargs)
    profile_dir = (config.get("chrome_user_data_dir") or "").strip()
    if profile_dir:
        kwargs.update(use_persistent_context=True, user_data_dir=profile_dir)
    return BrowserConfig(**kwargs)


def _login_wall_evidence(result, requested_url: str) -> PageResult:
    """The raw crawl result's own wall evidence, before normalization.

    Normalization keeps a failed render's status but drops its HTML and
    can fall back to the requested URL, so a login redirect that rendered
    "small" would lose both its form and its final URL. This view carries
    the redirected URL (or the result's own final URL), the raw status and
    the raw HTML into the shared detector instead.
    """
    final_url = (getattr(result, "redirected_url", None)
                 or getattr(result, "url", None) or requested_url)
    html = getattr(result, "html", "") or ""
    return PageResult(url=final_url, success=bool(getattr(result, "success", False)),
                      status_code=getattr(result, "status_code", None),
                      html=html, raw_html=html, markdown="")


def _with_html_links(page: PageResult) -> PageResult:
    """Fill missing crawl4ai links from the rendered HTML when available.

    A real crawl4ai result usually carries internal links; a normalized
    result without them must still let the listing analysis work on the
    same rendered page (and lets a probe's retained listing be reused).
    """
    if not page.success or page.internal_links:
        return page
    html = page.raw_html or page.html or ""
    if not html:
        return page
    soup = BeautifulSoup(html, "html.parser")
    for hidden in soup.find_all(["template", "noscript"]):
        hidden.decompose()
    links = []
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href") or ""
        if href:
            links.append({"href": urljoin(page.url, href),
                          "text": anchor.get_text(strip=True)})
    if not links:
        return page
    return dataclasses.replace(page, internal_links=links)


def _same_navigation_url(left: str, right: str) -> bool:
    """True when two absolute URLs name the same final navigation target."""
    if not left or not right:
        return False
    try:
        a, b = urlsplit(left), urlsplit(right)
    except ValueError:
        return False
    return (a.scheme.lower() == b.scheme.lower()
            and a.netloc.lower() == b.netloc.lower()
            and (a.path or "/") == (b.path or "/")
            and a.query == b.query)


def _reject_error_status(page: PageResult) -> PageResult:
    """An HTTP error page (404, 500...) is a failed load, not a listing."""
    status = page.status_code or 0
    if page.success and status >= 400:
        return dataclasses.replace(page, success=False, error=f"HTTP {status}")
    return page


class EngineSession:
    """``async with EngineSession(config, log) as s:`` one crawler per run.

    ``url`` is the run's starting page; with the config's enabled origins
    it decides whether this run reuses a saved sign-in profile. The app's
    flows pass it as the private runtime origin on the run's snapshot, so
    constructing without it stays valid.
    """

    def __init__(self, config: dict, log=None, url: str = ""):
        self.config = config
        self.log = log or (lambda _m: None)
        self.url = url
        self._crawler: Optional[AsyncWebCrawler] = None
        self._context = None
        self._listing_url = ""
        self._timeout = int(config.get("timeout_page_load", _PAGE_TIMEOUT_MS))
        # One origin for the whole signed run, decided before the crawler
        # starts; redirects and card links never reselect the profile.
        # An inconsistent explicit runtime opt-in fails closed here.
        self._sign_in_origin = site_profile.resolve_signed_origin(config, url)
        self._profile_lock = None
        self._probe_active = False
        self._probe_page = None
        self._probe_raw_final = ""
        self._probe_navigation = None
        self._probe_generation = 0
        self._probe_capture = None
        self._probe_response_page = None
        self._probe_response_handler = None

    @property
    def user_agent(self) -> str:
        return DESKTOP_UA

    async def __aenter__(self) -> "EngineSession":
        self._profile_lock = self._acquire_profile_lock()
        try:
            self._crawler = AsyncWebCrawler(
                config=build_browser_config(self.config, self.url))
            await self._crawler.start()
            strategy = self._crawler.crawler_strategy
            strategy.set_hook("after_goto", self._after_goto)
            try:
                # A before_goto listener binds the probe's final main-frame
                # response URL/status to the exact page it later evaluates.
                strategy.set_hook("before_goto", self._before_goto)
            except Exception:  # noqa: BLE001 - older/minimal strategies
                pass
            for hook_name, hook in (
                    ("before_retrieve_html", self._before_retrieve_html),
                    ("before_return_html", self._before_return_html)):
                try:
                    strategy.set_hook(hook_name, hook)
                except Exception:  # noqa: BLE001 - minimal/fake strategies
                    pass
        except BaseException:
            # Startup failed or was cancelled: a partially started crawler
            # is closed first (a half-open browser would keep the profile
            # locked at the OS level), and only then is our lock released.
            crawler, self._crawler = self._crawler, None
            if crawler is not None:
                try:
                    await crawler.close()
                except Exception:  # noqa: BLE001 - cleanup must not mask the error
                    pass
            self._release_profile_lock()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        crawler, self._crawler = self._crawler, None
        self._detach_probe_response_listener()
        try:
            if crawler is not None:
                await crawler.close()
        finally:
            # Held through actual closure — the other launcher (the sign-in
            # window) can only take the profile once Chromium is gone.
            self._release_profile_lock()

    def _acquire_profile_lock(self):
        """The signed profile's exclusive lock, taken before Chromium opens.

        Never falls back to another directory and never attaches to an
        already-running profile: contention is an error with close-and-retry
        guidance instead.
        """
        if not self._sign_in_origin:
            return None
        lock = site_profile.profile_lock(
            site_profile.profile_dir(self._sign_in_origin))
        try:
            if not lock.try_lock():
                raise site_profile.ProfileError(site_profile.PROFILE_IN_USE_MESSAGE)
        except OSError as exc:
            raise site_profile.ProfileError(
                site_profile.PROFILE_DIR_FAILED_MESSAGE) from exc
        return lock

    def _release_profile_lock(self) -> None:
        lock, self._profile_lock = self._profile_lock, None
        if lock is not None:
            lock.unlock()

    def _raise_if_login_wall(self, result, requested_url: str,
                             navigation=None) -> None:
        """Signed runs only, and only for the signed origin's own pages:
        wall evidence straight from the raw crawl result — its status,
        HTML and redirected URL — before normalization or a click-status
        check can drop any of it.

        A page of another origin keeps the public failure paths even in a
        signed run; the run's sign-in never applied to it.
        """
        if not self._sign_in_origin:
            return
        try:
            if site_profile.origin_key(requested_url) != self._sign_in_origin:
                return
        except ValueError:
            return
        evidence = _login_wall_evidence(result, requested_url)
        if isinstance(navigation, dict):
            nav_url = str(navigation.get("url") or "")
            nav_status = navigation.get("status")
            try:
                same_origin = (not nav_url
                               or site_profile.origin_key(nav_url) == self._sign_in_origin)
            except ValueError:
                same_origin = False
            if same_origin:
                evidence = dataclasses.replace(
                    evidence,
                    url=nav_url or evidence.url,
                    status_code=(nav_status if isinstance(nav_status, int)
                                 and not isinstance(nav_status, bool)
                                 else evidence.status_code))
        if site_profile.is_sign_in_wall(evidence):
            raise SignInWallError(SIGN_IN_WALL_MESSAGE)

    def _detach_probe_response_listener(self) -> None:
        page, self._probe_response_page = self._probe_response_page, None
        handler, self._probe_response_handler = self._probe_response_handler, None
        if page is not None and handler is not None:
            try:
                page.remove_listener("response", handler)
            except Exception:  # noqa: BLE001 - cleanup must not mask the run
                pass

    async def _before_goto(self, page, context=None, **_kwargs):
        """Attach the probe's main-frame response listener before navigation."""
        if not self._probe_active or page is None:
            return
        self._detach_probe_response_listener()
        self._probe_navigation = None
        self._probe_generation = 0
        self._probe_capture = None

        def _on_response(response):
            try:
                request = response.request
                if request is None or not request.is_navigation_request():
                    return
                main_frame = page.main_frame
                frame = request.frame
                same_frame = frame is main_frame
                if not same_frame:
                    try:
                        same_frame = frame == main_frame
                    except Exception:  # noqa: BLE001
                        same_frame = False
                if not same_frame:
                    return
                status = response.status
                url = response.url or request.url
                if not url or not isinstance(status, int):
                    return
                self._probe_generation += 1
                self._probe_navigation = {
                    "url": str(url), "status": int(status),
                    "generation": self._probe_generation,
                }
            except Exception:  # noqa: BLE001 - ignore unrelated response noise
                return

        try:
            page.on("response", _on_response)
        except Exception:  # noqa: BLE001 - minimal/fake page without events
            return
        self._probe_response_page = page
        self._probe_response_handler = _on_response

    def _probe_page_url(self, page) -> str:
        if page is None:
            return ""
        try:
            return str(getattr(page, "url", "") or "")
        except Exception:  # noqa: BLE001 - missing URL is missing evidence
            return ""

    async def _before_retrieve_html(self, page=None, context=None, **_kwargs):
        """Record the probe page URL/generation before crawl4ai captures HTML."""
        if not self._probe_active or page is None:
            return
        capture = self._probe_capture if isinstance(self._probe_capture, dict) else {}
        capture["pre_url"] = self._probe_page_url(page)
        capture["pre_generation"] = self._probe_generation
        self._probe_capture = capture

    async def _before_return_html(self, page=None, html=None, context=None,
                                  **_kwargs):
        """Record the exact URL/generation/HTML crawl4ai is about to return."""
        if not self._probe_active:
            return
        capture = self._probe_capture if isinstance(self._probe_capture, dict) else {}
        capture["return_url"] = self._probe_page_url(page)
        capture["return_generation"] = self._probe_generation
        capture["html"] = html if isinstance(html, str) else None
        self._probe_capture = capture

    def _probe_capture_agrees(self, page, expected: str,
                              navigation, capture) -> bool:
        """The crawl4ai capture URL/generation/HTML must match the final
        response and stay stable across the capture hooks."""
        if not isinstance(capture, dict):
            return False
        pre_url = capture.get("pre_url")
        return_url = capture.get("return_url")
        pre_gen = capture.get("pre_generation")
        return_gen = capture.get("return_generation")
        html = capture.get("html")
        if (not isinstance(pre_url, str) or not pre_url
                or not isinstance(return_url, str) or not return_url
                or not isinstance(pre_gen, int) or not isinstance(return_gen, int)
                or pre_gen != return_gen
                or not _same_navigation_url(pre_url, return_url)
                or not isinstance(html, str)):
            return False
        raw_html = getattr(page, "raw_html", "") or ""
        if not raw_html or html != raw_html:
            return False
        try:
            if site_profile.origin_key(return_url) != expected:
                return False
        except ValueError:
            return False
        if not isinstance(navigation, dict):
            return False
        nav_url = str(navigation.get("url") or "")
        if (not nav_url or not _same_navigation_url(return_url, nav_url)
                or navigation.get("generation") != return_gen):
            return False
        return True

    async def _after_goto(self, page, context=None, **_kwargs):
        # Kept so cookies can be handed to yt-dlp for protected media links.
        self._context = context
        # Only a probe retains the rendered page, and only until it returns.
        if self._probe_active and page is not None:
            self._probe_page = page
        return page

    def _run_config(self, **kwargs) -> CrawlerRunConfig:
        base = dict(cache_mode=CacheMode.BYPASS, page_timeout=self._timeout,
                    verbose=False)
        base.update(kwargs)
        return CrawlerRunConfig(**base)

    async def render(self, url: str) -> PageResult:
        """Load a listing page and scroll layouts that need lazy loading."""
        model_path = is_model_video_listing(url)
        page = await self._render_listing(url, scan_full_page=not model_path)
        if model_path and page.success and not has_model_video_grid(page):
            # The same route can serve a different layout that needs scrolling.
            page = await self._render_listing(url, scan_full_page=True)
        if page.success:
            self._listing_url = page.url or url
        return page

    async def _render_listing(self, url: str, *, scan_full_page: bool) -> PageResult:
        if self._probe_active:
            # A retry must never reuse evidence from an earlier attempt.
            self._probe_page = None
            self._probe_raw_final = ""
            self._probe_navigation = None
            self._probe_generation = 0
            self._probe_capture = None
            self._detach_probe_response_listener()
        result = await self._crawler.arun(url=url, config=self._run_config(
            session_id=_LISTING, wait_until="networkidle",
            scan_full_page=scan_full_page,
            delay_before_return_html=1.0))
        navigation = self._probe_navigation if self._probe_active else None
        if self._probe_active:
            self._probe_raw_final = str(
                getattr(result, "redirected_url", None)
                or getattr(result, "url", None) or url)
        self._raise_if_login_wall(result, url, navigation=navigation)
        page = _reject_error_status(
            to_page_result(_accept_small_pages(result), url))
        return _with_html_links(page)

    async def probe_signin(self, url: str) -> SignInProbeResult:
        """Bounded rendered saved-sign-in probe in this locked session.

        Uses the normal listing render path (cache bypass, normal wait and
        existing wall detection) and evaluates positive logout evidence on
        the page retained from ``_after_goto`` after the final render. The
        final main-frame response URL/status and the evaluated document URL
        must agree so delayed navigations cannot borrow an earlier page.
        Raw wall evidence wins; render/evaluation failures are unverified.
        References, listeners and evidence are cleared in ``finally``.
        """
        self._probe_active = True
        self._probe_page = None
        self._probe_raw_final = ""
        self._probe_navigation = None
        self._probe_generation = 0
        self._probe_capture = None
        try:
            try:
                expected = site_profile.origin_key(url)
            except ValueError:
                return SignInProbeResult(site_profile.UNVERIFIED, None)
            try:
                page = await self.render(url)
            except SignInWallError:
                return SignInProbeResult(site_profile.SIGNED_OUT, None)
            except Exception:  # noqa: BLE001 - timeout/failure is unverified
                return SignInProbeResult(site_profile.UNVERIFIED, None)

            page_handle = self._probe_page
            raw_final = self._probe_raw_final
            nav_before = (dict(self._probe_navigation)
                          if isinstance(self._probe_navigation, dict) else None)
            capture = (dict(self._probe_capture)
                       if isinstance(self._probe_capture, dict) else None)
            if capture is not None and not self._probe_capture_agrees(
                    page, expected, nav_before, capture):
                return SignInProbeResult(site_profile.UNVERIFIED, None)
            observed_pre = ""
            if page_handle is not None:
                try:
                    observed_pre = str(getattr(page_handle, "url", "") or "")
                except Exception:  # noqa: BLE001 - treat as missing evidence
                    observed_pre = ""
            if nav_before is not None:
                final_url = str(nav_before.get("url") or "")
                final_status = nav_before.get("status")
                if not final_url or not isinstance(final_status, int):
                    return SignInProbeResult(site_profile.UNVERIFIED, None)
                final_page = dataclasses.replace(
                    page, url=final_url, status_code=final_status)
            else:
                # Fallback for minimal/fake pages without response events.
                if (not observed_pre or not raw_final
                        or not _same_navigation_url(observed_pre, raw_final)):
                    return SignInProbeResult(site_profile.UNVERIFIED, None)
                final_page = (dataclasses.replace(page, url=observed_pre)
                              if page.url != observed_pre else page)
            # Pre-check response/navigation eligibility before evaluating so
            # an error page or foreign redirect never runs the predicate.
            if site_profile.classify_signin_status(
                    final_page, expected, rendered_evidence=True
            ) != site_profile.SIGNED_IN:
                status = site_profile.classify_signin_status(
                    final_page, expected, rendered_evidence=None)
                return SignInProbeResult(status, None)
            evidence = False
            eval_url = observed_pre
            if page_handle is not None:
                timeout = min(_PROBE_EVAL_TIMEOUT_S,
                              max(0.001, self._timeout / 1000.0))
                try:
                    raw_evidence = await asyncio.wait_for(
                        page_handle.evaluate(_LOGOUT_PROBE_JS, expected),
                        timeout=timeout)
                    if isinstance(raw_evidence, dict):
                        evidence = raw_evidence
                        eval_url = str(raw_evidence.get("url") or "") or eval_url
                    else:
                        evidence = raw_evidence
                        if not eval_url:
                            eval_url = str(
                                getattr(page_handle, "url", "") or "")
                except Exception:  # noqa: BLE001 - evaluation failure unverified
                    evidence = False
            nav_after = (dict(self._probe_navigation)
                         if isinstance(self._probe_navigation, dict) else None)
            if nav_before is not None:
                if (nav_after is None
                        or nav_after.get("url") != nav_before.get("url")
                        or nav_after.get("status") != nav_before.get("status")
                        or nav_after.get("generation") != nav_before.get("generation")):
                    return SignInProbeResult(site_profile.UNVERIFIED, None)
            if capture is not None:
                if (nav_after is None
                        or nav_after.get("generation") != capture.get("return_generation")
                        or not _same_navigation_url(
                            str(nav_after.get("url") or ""),
                            str(capture.get("return_url") or ""))
                        or self._probe_generation != capture.get("return_generation")):
                    return SignInProbeResult(site_profile.UNVERIFIED, None)
            if not eval_url or not _same_navigation_url(eval_url, final_page.url):
                return SignInProbeResult(site_profile.UNVERIFIED, None)
            status = site_profile.classify_signin_status(
                final_page, expected, rendered_evidence=evidence)
            if status == site_profile.SIGNED_IN:
                return SignInProbeResult(status, final_page)
            return SignInProbeResult(status, None)
        finally:
            self._detach_probe_response_listener()
            self._probe_page = None
            self._probe_raw_final = ""
            self._probe_navigation = None
            self._probe_generation = 0
            self._probe_capture = None
            self._probe_active = False

    async def click_next(self, n: int, previous_first_url: str) -> Optional[PageResult]:
        """Click to page ``n`` in the listing tab; None if nothing changed."""
        prev = previous_first_url.replace("\\", "\\\\").replace("'", "\\'")
        wait = ("js:() => ![...document.querySelectorAll('a[href]')]"
                f".some(a => a.href === '{prev}')")
        try:
            result = await self._crawler.arun(url=self._listing_url, config=self._run_config(
                session_id=_LISTING, js_code=next_page_js(n), js_only=True,
                wait_for=wait, wait_for_timeout=_CLICK_WAIT_MS,
                delay_before_return_html=1.0))
        except Exception as exc:  # noqa: BLE001 - a failed click is "no page"
            self.log(f"  Could not click to page {n}: {exc}")
            return None
        # Before the non-success drop: a login wall behind a click is a
        # wall, not an unreachable page.
        self._raise_if_login_wall(result, self._listing_url)
        if not _accept_small_pages(result).success:
            return None
        page = to_page_result(result, self._listing_url)
        if _links_to(page, previous_first_url):
            return None  # nothing was clicked, or the cards did not change
        self._listing_url = page.url or self._listing_url
        return page

    async def render_detail(self, url: str, play_js: str = "") -> Tuple[PageResult, List[dict]]:
        """Load a video page (optionally pressing play) and capture its traffic."""
        kwargs = dict(session_id=_DETAIL, wait_until="networkidle",
                      capture_network_requests=True, delay_before_return_html=1.0)
        if play_js:
            kwargs.update(js_code=play_js, delay_before_return_html=4.0)
        result = await self._crawler.arun(url=url, config=self._run_config(**kwargs))
        self._raise_if_login_wall(result, url)
        return (_reject_error_status(to_page_result(_accept_small_pages(result), url)),
                list(result.network_requests or []))

    async def cookies(self, url: str) -> List[dict]:
        """Cookies for ``url`` from the session, or [].

        A signed run serves exactly one origin: a target outside it is
        rejected before the browser jar is even queried — a login
        provider's or a CDN sibling's page can never pull the signed
        session's cookies. Within the origin, the query uses the actual
        target URL (path included) so the jar applies its own
        domain/path/secure rules, and the export is bounded to the origin
        host. A public run keeps the existing origin-only query.
        """
        if self._context is None:
            return []
        if self._sign_in_origin:
            try:
                if site_profile.origin_key(url) != self._sign_in_origin:
                    return []
            except ValueError:
                return []
            try:
                raw = await self._context.cookies([url])
            except Exception:  # noqa: BLE001 - cookies are a best-effort extra
                return []
            return site_profile.cookies_bound_to_origin(raw, self._sign_in_origin)
        parts = urlsplit(url)
        try:
            return await self._context.cookies([f"{parts.scheme}://{parts.netloc}"])
        except Exception:  # noqa: BLE001 - cookies are a best-effort extra
            return []
