/* AliaCineStudio workspace. Plain browser JavaScript, no dependencies, no network except same-origin API calls. */
(function () {
  "use strict";

  // ---------------------------------------------------------------- pure helpers (unit-tested in Node)
  var VIEWS = ["face", "costume", "body"];
  var STAGES = [
    { id: "storyboard", name: "Script / Storyboard", where: "here" },
    { id: "keyframes", name: "Keyframes", where: "here" },
    { id: "clips", name: "Clip synthesis", where: "generator" },
    { id: "audio", name: "Audio / Subtitles", where: "generator" },
    { id: "stitch", name: "Final stitch", where: "generator" }
  ];

  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function fmtTime(total) { return pad(Math.floor(total / 60)) + ":" + pad(Math.round(total % 60)); }

  function escapeRegExp(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
  function mentioned(prompt, name) {
    if (!name) { return false; }
    return new RegExp("(^|[^\\w])" + escapeRegExp(name) + "($|[^\\w])", "i").test(prompt || "");
  }

  // Mirrors the server rule (the server stays the source of truth for the final prompt).
  function frameSource(project, index) {
    var shot = project.shots[index];
    if (shot.start_frame) { return { source: "scene", ref_id: shot.start_frame }; }
    if (index === 0 && project.opening_frame) { return { source: "opening", ref_id: project.opening_frame }; }
    if (index > 0 && project.chain_last_frame) { return { source: "chain", ref_id: null }; }
    return { source: "none", ref_id: null };
  }

  function runtime(project) {
    return project.shots.reduce(function (sum, s) { return sum + (s.seconds || 8); }, 0);
  }

  function pipelineStages(project) {
    var n = project.shots.length;
    var ready = n > 0 && project.shots.every(function (s) { return s.prompt && s.prompt.trim(); });
    var anchored = project.shots.filter(function (_, i) { return frameSource(project, i).source !== "none"; }).length;
    return STAGES.map(function (st) {
      var out = { id: st.id, name: st.name, state: "idle", detail: "" };
      if (st.id === "storyboard") {
        out.state = ready ? "done" : (n > 0 ? "active" : "idle");
        out.detail = n ? (ready ? n + " shots ready" : "Some prompts are empty") : "Add your first shot";
      } else if (st.id === "keyframes") {
        out.state = n && anchored === n ? "done" : (anchored > 0 ? "active" : "idle");
        out.detail = n ? anchored + " of " + n + " shots anchored" : "No shots yet";
      } else {
        out.state = "external";
        out.detail = "Runs in the generator";
      }
      return out;
    });
  }

  var helpers = { fmtTime: fmtTime, mentioned: mentioned, frameSource: frameSource, runtime: runtime, pipelineStages: pipelineStages };
  if (typeof document === "undefined") {
    if (typeof module !== "undefined") { module.exports = helpers; }
    return;
  }

  // ---------------------------------------------------------------- state and plumbing
  var API = "/api/studio";
  var state = {
    caps: null, frames: [], chars: [], composed: null, selected: 0, panel: "storyboard",
    editing: null, draft: { name: "", role: "", traits: "", images: [] },
    project: { title: "", aspect: "16:9", opening_frame: null, chain_last_frame: false, auto_detect_characters: true, shots: [] }
  };
  var imageMeta = {};   // ref id -> metadata, for captions
  var composeSeq = 0;

  function $(id) { return document.getElementById(id); }

  function h(tag, props) {
    var el = document.createElement(tag);
    Object.keys(props || {}).forEach(function (k) {
      var v = props[k];
      if (v === null || v === undefined || v === false) { return; }
      if (k === "text") { el.textContent = v; }
      else if (k === "class") { el.className = v; }
      else if (k.slice(0, 2) === "on") { el.addEventListener(k.slice(2), v); }
      else { el.setAttribute(k, v === true ? "" : v); }
    });
    for (var i = 2; i < arguments.length; i++) {
      var c = arguments[i];
      if (c !== null && c !== undefined) { el.appendChild(typeof c === "string" ? document.createTextNode(c) : c); }
    }
    return el;
  }
  function clear(el) { while (el.firstChild) { el.removeChild(el.firstChild); } return el; }

  function api(method, path, body, extraHeaders) {
    var headers = { "X-AliaCine-Client": "studio" };
    var init = { method: method, headers: headers };
    if (body !== undefined && !(body instanceof Blob)) { headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
    if (body instanceof Blob) { init.body = body; headers["Content-Type"] = "application/octet-stream"; }
    Object.keys(extraHeaders || {}).forEach(function (k) { headers[k] = extraHeaders[k]; });
    return fetch(API + path, init).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) { throw new Error((data.error && data.error.message) || ("Request failed (" + res.status + ")")); }
        return data;
      });
    });
  }

  function toast(message, kind) {
    var el = h("div", { class: "toast " + (kind || ""), text: message });
    $("toasts").appendChild(el);
    setTimeout(function () { if (el.parentNode) { el.parentNode.removeChild(el); } }, kind === "bad" ? 6500 : 3200);
  }
  function fail(err) { toast(err && err.message ? err.message : "Something went wrong.", "bad"); }

  function debounce(fn, ms) {
    var t = null;
    var wrapped = function () { var a = arguments; clearTimeout(t); t = setTimeout(function () { fn.apply(null, a); }, ms); };
    wrapped.flush = function () { clearTimeout(t); fn(); };
    return wrapped;
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(function () { toast("Copied", "ok"); }, fallback);
    }
    return fallback();
    function fallback() {
      var ta = h("textarea", { "aria-hidden": "true" });
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      toast(ok ? "Copied" : "Copy failed. Select the text and copy it manually.", ok ? "ok" : "bad");
    }
  }

  function setSaveState(text, cls) { var el = $("save-state"); el.textContent = text; el.className = "save-state " + (cls || ""); }
  function shot() { return state.project.shots[state.selected] || null; }
  function imgUrl(id) { return API + "/references/" + id; }
  function aspectOf(id) { return imageMeta[id] ? imageMeta[id].aspect : null; }

  // ---------------------------------------------------------------- persistence and composing
  var scheduleSave = debounce(function () {
    setSaveState("Saving...", "is-dirty");
    api("PUT", "/project", serialisable()).then(function () { setSaveState("Saved"); return compose(true); })
      .catch(function (e) { setSaveState("Not saved", "is-error"); fail(e); });
  }, 600);

  function serialisable() {
    var p = state.project;
    return {
      title: p.title, aspect: p.aspect, opening_frame: p.opening_frame, chain_last_frame: p.chain_last_frame,
      auto_detect_characters: p.auto_detect_characters,
      shots: p.shots.map(function (s) {
        return { title: s.title, prompt: s.prompt, start_frame: s.start_frame || null, characters: s.characters || [], seconds: s.seconds || null };
      })
    };
  }
  function touch() { setSaveState("Unsaved", "is-dirty"); scheduleSave(); renderStrip(); renderPipeline(); }

  function compose(quiet) {
    var mine = ++composeSeq;
    return api("POST", "/compose", {}).then(function (data) {
      if (mine !== composeSeq) { return; }
      state.composed = data;
      renderInspectorPreview(); renderStrip(); renderPipeline();
      if (!quiet) {
        toast("Composed " + data.shots.length + " shot" + (data.shots.length === 1 ? "" : "s") +
          (data.warnings.length ? " with " + data.warnings.length + " warning" + (data.warnings.length === 1 ? "" : "s") : ""),
          data.warnings.length ? "" : "ok");
      }
    }).catch(fail);
  }
  function composeNow() { scheduleSave.flush(); }

  // ---------------------------------------------------------------- rendering: storyboard
  function renderStrip() {
    var strip = clear($("shot-strip"));
    var shots = state.project.shots, t = 0;
    $("strip-empty").hidden = shots.length > 0;
    $("runtime").textContent = shots.length + (shots.length === 1 ? " shot - " : " shots - ") + fmtTime(runtime(state.project));
    shots.forEach(function (s, i) {
      var src = frameSource(state.project, i);
      var box = h("div", { class: "frame-box" });
      box.style.setProperty("--ar", state.project.aspect.replace(":", " / "));
      if (src.ref_id) { box.appendChild(h("img", { src: imgUrl(src.ref_id), alt: "", loading: "lazy" })); }
      else { box.textContent = src.source === "chain" ? "chained" : "no frame"; }
      var chips = h("div", { class: "shot-chips" });
      var present = charsInShot(s);
      present.slice(0, 3).forEach(function (c) { chips.appendChild(h("span", { class: "chip-mini badge", text: c.name })); });
      if (present.length > 3) { chips.appendChild(h("span", { class: "badge", text: "+" + (present.length - 3) })); }
      var warn = state.composed && state.composed.shots[i] ? state.composed.shots[i].warnings.length : 0;
      if (warn) { chips.appendChild(h("span", { class: "badge warn", text: warn + " !" })); }
      var btn = h("button", { class: "shot-btn", type: "button", "aria-label": "Shot " + (i + 1) + ": " + (s.title || "untitled"),
          "aria-pressed": i === state.selected ? "true" : "false", onclick: function () { selectShot(i); } },
        box,
        h("div", { class: "shot-meta" }, h("span", { class: "shot-num", text: pad(i + 1) }),
          h("span", { class: "shot-time", text: fmtTime(t) + "-" + fmtTime(t + (s.seconds || 8)) })),
        h("p", { class: "shot-name", text: s.title || "Untitled shot" }), chips);
      t += s.seconds || 8;
      strip.appendChild(h("li", { class: "shot" + (i === state.selected ? " is-selected" : "") }, btn));
    });
  }

  function charsInShot(s) {
    return state.chars.filter(function (c) {
      return (s.characters || []).indexOf(c.id) >= 0 || (state.project.auto_detect_characters && mentioned(s.prompt, c.name));
    });
  }

  function selectShot(i) {
    state.selected = Math.max(0, Math.min(i, state.project.shots.length - 1));
    renderStrip(); renderInspector();
    var sel = document.querySelector(".shot.is-selected");
    if (sel && sel.scrollIntoView) { sel.scrollIntoView({ block: "nearest", inline: "nearest" }); }
  }

  function renderInspector() {
    var s = shot(), has = !!s;
    ["shot-title", "shot-prompt", "shot-seconds", "shot-frame", "btn-copy-shot", "btn-delete-shot"].forEach(function (id) { $(id).disabled = !has; });
    $("inspector-title").textContent = has ? "Shot " + (state.selected + 1) : "No shot selected";
    $("shot-title").value = has ? s.title : "";
    $("shot-prompt").value = has ? s.prompt : "";

    var secs = clear($("shot-seconds")), lim = state.caps ? state.caps.limits.seconds : [4, 12];
    for (var n = lim[0]; n <= lim[1]; n++) { secs.appendChild(h("option", { value: String(n), text: n + " s" })); }
    secs.value = String(has && s.seconds ? s.seconds : 8);

    var sel = clear($("shot-frame"));
    sel.appendChild(h("option", { value: "", text: "Automatic (opening / chain)" }));
    state.frames.forEach(function (f) { sel.appendChild(h("option", { value: f.id, text: f.name + " (" + f.aspect + ")" })); });
    sel.value = has && s.start_frame ? s.start_frame : "";

    var chips = clear($("shot-characters"));
    if (!state.chars.length) { chips.appendChild(h("span", { class: "hint", text: "No characters yet. Add them in the Characters tab." })); }
    state.chars.forEach(function (c) {
      var explicit = has && (s.characters || []).indexOf(c.id) >= 0;
      var auto = has && !explicit && state.project.auto_detect_characters && mentioned(s.prompt, c.name);
      chips.appendChild(h("button", { class: "chip" + (auto ? " is-auto" : ""), type: "button", text: c.name, "aria-pressed": explicit ? "true" : "false",
        title: auto ? "Detected in the prompt. Click to pin." : "Toggle", onclick: function () { toggleShotCharacter(c.id); } }));
    });
    renderInspectorPreview();
  }

  function renderInspectorPreview() {
    var info = state.composed && state.composed.shots[state.selected];
    var pre = $("prompt-preview"), badges = clear($("shot-source")), refs = clear($("shot-refs")), warns = clear($("shot-warnings"));
    if (!info || !shot()) { pre.textContent = "Compose to preview."; return; }
    pre.textContent = info.final_prompt || "(empty prompt)";
    var sf = info.start_frame, label = { scene: "Own starting frame", opening: "Film opening frame", chain: "Chained from shot " + sf.from_shot, none: "No starting frame" }[sf.source];
    badges.appendChild(h("span", { class: "badge " + (sf.source === "none" ? "" : "ok"), text: label }));
    info.characters.forEach(function (c) { badges.appendChild(h("span", { class: "badge info", text: c.name + (c.source === "mentioned" ? " (detected)" : "") })); });
    info.reference_images.forEach(function (r) {
      refs.appendChild(h("figure", {}, h("img", { src: imgUrl(r.ref_id), alt: r.view + " reference" }), h("figcaption", { text: r.view })));
    });
    info.warnings.forEach(function (w) { warns.appendChild(h("li", { text: w })); });
  }

  function toggleShotCharacter(id) {
    var s = shot(); if (!s) { return; }
    var list = s.characters || (s.characters = []), at = list.indexOf(id);
    if (at >= 0) { list.splice(at, 1); } else { list.push(id); }
    touch(); renderInspector();
  }

  function addShot() {
    var max = state.caps ? state.caps.limits.max_shots : 30;
    if (state.project.shots.length >= max) { toast("A film can have at most " + max + " shots.", "bad"); return; }
    state.project.shots.push({ title: "", prompt: "", start_frame: null, characters: [], seconds: 8 });
    state.selected = state.project.shots.length - 1;
    touch(); renderInspector(); showPanel("storyboard"); $("shot-prompt").focus();
  }
  function deleteShot() {
    if (!shot() || !confirm("Delete shot " + (state.selected + 1) + "?")) { return; }
    state.project.shots.splice(state.selected, 1);
    state.selected = Math.max(0, Math.min(state.selected, state.project.shots.length - 1));
    touch(); renderInspector();
  }

  // ---------------------------------------------------------------- rendering: starting frames
  function renderFrames() {
    var p = state.project, open = p.opening_frame, fig = $("opening-preview");
    $("drop-opening").hidden = !!open; fig.hidden = !open;
    if (open) {
      var meta = imageMeta[open];
      $("opening-img").src = imgUrl(open);
      $("opening-aspect").textContent = meta ? meta.aspect : "";
      $("opening-aspect").className = "badge " + (meta && meta.aspect === p.aspect ? "ok" : "warn");
      $("opening-meta").textContent = meta ? meta.width + "x" + meta.height + (meta.aspect === p.aspect ? " - matches film" : " - differs from " + p.aspect + ", may be cropped") : "";
      fig.querySelector(".frame-box").style.setProperty("--ar", meta ? meta.width + " / " + meta.height : "16 / 9");
    }
    var aspects = clear($("target-aspect"));
    (state.caps ? state.caps.limits.aspects : ["16:9"]).forEach(function (a) { aspects.appendChild(h("option", { value: a, text: a })); });
    aspects.value = p.aspect;
    $("chk-chain").checked = !!p.chain_last_frame;

    var lib = clear($("frame-library"));
    $("frame-empty").hidden = state.frames.length > 0;
    state.frames.forEach(function (f) {
      var box = h("div", { class: "frame-box" }, h("img", { src: imgUrl(f.id), alt: f.name, loading: "lazy" }));
      box.style.setProperty("--ar", f.width + " / " + f.height);
      lib.appendChild(h("div", { class: "lib-item" }, box,
        h("button", { class: "btn btn-danger lib-del", type: "button", "aria-label": "Delete " + f.name, text: "Delete", onclick: function () { deleteReference(f.id); } }),
        h("div", { class: "lib-cap" }, h("span", { text: f.aspect }), h("span", { text: f.width + "x" + f.height }))));
    });
  }

  // ---------------------------------------------------------------- rendering: characters
  function renderChars() {
    var list = clear($("char-list"));
    $("char-empty").hidden = state.chars.length > 0;
    state.chars.forEach(function (c) {
      var face = (c.images || [])[0];
      var avatar = h("span", { class: "avatar" }, face ? h("img", { src: imgUrl(face.ref_id), alt: "" }) : (c.name || "?").charAt(0).toUpperCase());
      list.appendChild(h("li", {}, h("button", { type: "button", class: state.editing === c.id ? "is-active" : "", onclick: function () { editCharacter(c.id); } },
        avatar, h("span", {}, h("strong", { text: c.name }), h("br"), h("span", { class: "muted", text: c.role || "No role set" })))));
    });
    renderCharForm();
  }

  function renderCharForm() {
    var d = state.draft;
    $("char-form-title").textContent = state.editing ? "Edit character" : "New character";
    $("char-name").value = d.name; $("char-role").value = d.role; $("char-traits").value = d.traits;
    $("traits-count").textContent = d.traits.length + " / 600";
    $("btn-char-delete").hidden = !state.editing;
    var ul = clear($("char-images"));
    d.images.forEach(function (img, i) {
      var sel = h("select", { "aria-label": "Image view", onchange: function (e) { d.images[i].view = e.target.value; previewLock(); } });
      VIEWS.forEach(function (v) { sel.appendChild(h("option", { value: v, text: v })); });
      sel.value = img.view;
      ul.appendChild(h("li", {}, h("img", { src: imgUrl(img.ref_id), alt: img.view + " reference" }), sel, h("span", { class: "spacer" }),
        h("button", { class: "btn btn-danger", type: "button", text: "Remove", onclick: function () { d.images.splice(i, 1); renderCharForm(); previewLock(); } })));
    });
    $("drop-char").hidden = d.images.length >= (state.caps ? state.caps.limits.max_images_per_character : 5);
  }

  var previewLock = debounce(function () {
    var d = state.draft, pre = $("lock-preview");
    if (!d.name.trim()) { pre.textContent = "Fill in a name to preview."; return; }
    api("POST", "/characters/preview", draftPayload()).then(function (r) { pre.textContent = r.block; })
      .catch(function (e) { pre.textContent = e.message; });
  }, 350);

  function draftPayload() { var d = state.draft; return { name: d.name.trim(), role: d.role.trim(), traits: d.traits.trim(), images: d.images }; }
  function newCharacter() { state.editing = null; state.draft = { name: "", role: "", traits: "", images: [] }; renderChars(); previewLock(); $("char-name").focus(); }
  function editCharacter(id) {
    var c = state.chars.filter(function (x) { return x.id === id; })[0]; if (!c) { return; }
    state.editing = id;
    state.draft = { name: c.name, role: c.role || "", traits: c.traits || "", images: (c.images || []).map(function (i) { return { ref_id: i.ref_id, view: i.view }; }) };
    renderChars(); previewLock();
  }
  function saveCharacter(ev) {
    ev.preventDefault();
    var call = state.editing ? api("PUT", "/characters/" + state.editing, draftPayload()) : api("POST", "/characters", draftPayload());
    call.then(function (c) { state.editing = c.id; return loadCharacters(); })
      .then(function () { toast("Character saved", "ok"); renderChars(); renderInspector(); compose(true); }).catch(fail);
  }
  function deleteCharacter() {
    if (!state.editing || !confirm("Delete this character?")) { return; }
    var id = state.editing;
    api("DELETE", "/characters/" + id).then(function () {
      state.project.shots.forEach(function (s) { s.characters = (s.characters || []).filter(function (x) { return x !== id; }); });
      state.editing = null; state.draft = { name: "", role: "", traits: "", images: [] };
      return loadCharacters();
    }).then(function () { renderChars(); renderInspector(); touch(); }).catch(fail);
  }

  // ---------------------------------------------------------------- rendering: pipeline
  function renderPipeline() {
    var ol = clear($("pipeline"));
    pipelineStages(state.project).forEach(function (st) {
      ol.appendChild(h("li", { class: "stage", "data-state": st.state, "aria-current": st.state === "active" ? "step" : null },
        h("h3", { text: st.name }), h("p", { text: st.detail })));
    });
    var p = state.project, anchored = p.shots.filter(function (_, i) { return frameSource(p, i).source !== "none"; }).length;
    var locked = state.chars.filter(function (c) { return c.traits || (c.images || []).length; }).length;
    var cards = clear($("pipeline-cards"));
    [[p.shots.length, "Shots"], [fmtTime(runtime(p)), "Runtime"], [anchored + "/" + p.shots.length, "Anchored shots"], [locked, "Characters locked"]]
      .forEach(function (x) { cards.appendChild(h("div", { class: "stat" }, h("b", { text: String(x[0]) }), h("span", { text: x[1] }))); });
  }

  // ---------------------------------------------------------------- uploads
  var picker = null;
  function acceptFiles(files, kind) {
    var lim = state.caps.limits, ok = [];
    Array.prototype.forEach.call(files, function (f) {
      if (["image/png", "image/jpeg", "image/webp"].indexOf(f.type) < 0) { toast(f.name + ": only PNG, JPEG or WebP images.", "bad"); }
      else if (f.size > lim.max_upload_bytes) { toast(f.name + " is larger than " + Math.round(lim.max_upload_bytes / 1048576) + " MB.", "bad"); }
      else { ok.push(f); }
    });
    return ok.reduce(function (chain, f) {
      return chain.then(function (done) {
        return api("POST", "/references/" + kind, f, { "X-Filename": encodeURIComponent(f.name) }).then(function (ref) { imageMeta[ref.id] = ref; done.push(ref); return done; });
      });
    }, Promise.resolve([])).catch(function (e) { fail(e); return []; });
  }
  function choose(kind, multiple, handler) {
    picker = { kind: kind, handler: handler };
    var input = $("file-input"); input.multiple = multiple; input.value = ""; input.click();
  }
  function bindDrop(btn, kind, multiple, handler) {
    btn.addEventListener("click", function () { choose(kind, multiple, handler); });
    ["dragenter", "dragover"].forEach(function (n) { btn.addEventListener(n, function (e) { e.preventDefault(); btn.classList.add("is-over"); }); });
    ["dragleave", "drop"].forEach(function (n) { btn.addEventListener(n, function (e) { e.preventDefault(); btn.classList.remove("is-over"); }); });
    btn.addEventListener("drop", function (e) { if (e.dataTransfer && e.dataTransfer.files.length) { run(kind, multiple ? e.dataTransfer.files : [e.dataTransfer.files[0]], handler); } });
  }
  function run(kind, files, handler) { acceptFiles(files, kind).then(function (refs) { if (refs.length) { handler(refs); } }); }

  function onOpening(refs) { state.project.opening_frame = refs[0].id; return loadReferences().then(function () { touch(); renderFrames(); }); }
  function onFrames(refs) { return loadReferences().then(function () { toast(refs.length + " starting frame" + (refs.length === 1 ? "" : "s") + " added", "ok"); renderFrames(); renderInspector(); }); }
  function onCharImages(refs) {
    var max = state.caps.limits.max_images_per_character;
    refs.forEach(function (r) {
      if (state.draft.images.length < max && !state.draft.images.some(function (i) { return i.ref_id === r.id; })) {
        state.draft.images.push({ ref_id: r.id, view: VIEWS[Math.min(state.draft.images.length, VIEWS.length - 1)] });
      }
    });
    renderCharForm(); previewLock();
  }
  function deleteReference(id) {
    api("DELETE", "/references/" + id).then(function () { return loadReferences(); }).then(function () { renderFrames(); renderInspector(); }).catch(fail);
  }

  // ---------------------------------------------------------------- loading
  function loadReferences() {
    return api("GET", "/references").then(function (r) {
      state.frames = r.references.filter(function (x) { return x.kind === "start_frame"; });
      r.references.forEach(function (x) { imageMeta[x.id] = x; });
    });
  }
  function loadCharacters() { return api("GET", "/characters").then(function (r) { state.chars = r.characters; }); }

  // ---------------------------------------------------------------- navigation and shortcuts
  var PANELS = ["storyboard", "frames", "characters", "pipeline"];
  function showPanel(name) {
    if (PANELS.indexOf(name) < 0) { name = "storyboard"; }
    state.panel = name;
    PANELS.forEach(function (p) { var el = $("panel-" + p); el.hidden = p !== name; el.classList.toggle("is-active", p === name); });
    Array.prototype.forEach.call(document.querySelectorAll(".nav-btn"), function (b) {
      var on = b.getAttribute("data-panel") === name; b.classList.toggle("is-active", on);
      if (on) { b.setAttribute("aria-current", "page"); } else { b.removeAttribute("aria-current"); }
    });
    if (location.hash.slice(1) !== name) { history.replaceState(null, "", "#" + name); }
    if (name === "frames") { renderFrames(); } else if (name === "characters") { renderChars(); } else if (name === "pipeline") { renderPipeline(); }
  }

  function allPrompts() {
    return (state.composed ? state.composed.shots : []).map(function (s) {
      return "SHOT " + s.index + (s.title ? " - " + s.title : "") + "\n" + s.final_prompt;
    }).join("\n\n----\n\n");
  }

  document.addEventListener("keydown", function (e) {
    var t = e.target, typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
    var mod = e.ctrlKey || e.metaKey;
    if (mod && e.key === "Enter") { e.preventDefault(); composeNow(); return; }
    if (mod && (e.key === "s" || e.key === "S")) { e.preventDefault(); composeNow(); return; }
    if (typing || mod || e.altKey) { return; }
    var k = e.key;
    if (k === "n" || k === "N") { e.preventDefault(); addShot(); }
    else if (k === "[") { selectShot(state.selected - 1); }
    else if (k === "]") { selectShot(state.selected + 1); }
    else if (k === "Delete" && state.panel === "storyboard") { deleteShot(); }
    else if (k >= "1" && k <= "4") { showPanel(PANELS[Number(k) - 1]); }
    else if (k === "i" || k === "I") { $("btn-toggle-inspector").click(); }
    else if (k === "g" || k === "G") { location.assign("/"); }
    else if (k === "?") { var d = $("shortcuts"); if (d.showModal) { d.showModal(); } }
  });

  // ---------------------------------------------------------------- wiring
  function wire() {
    Array.prototype.forEach.call(document.querySelectorAll(".nav-btn"), function (b) { b.addEventListener("click", function () { showPanel(b.getAttribute("data-panel")); }); });
    $("btn-compose").addEventListener("click", composeNow); $("bar-compose").addEventListener("click", composeNow);
    $("btn-copy-all").addEventListener("click", function () { copyText(allPrompts()); }); $("bar-copy").addEventListener("click", function () { copyText(allPrompts()); });
    $("btn-help").addEventListener("click", function () { var d = $("shortcuts"); if (d.showModal) { d.showModal(); } });
    $("btn-add-shot").addEventListener("click", addShot); $("btn-delete-shot").addEventListener("click", deleteShot);
    $("btn-copy-shot").addEventListener("click", function () { var s = state.composed && state.composed.shots[state.selected]; if (s) { copyText(s.final_prompt); } });
    $("btn-toggle-inspector").addEventListener("click", function () {
      var board = document.querySelector(".board"), hide = !board.classList.contains("inspector-hidden");
      board.classList.toggle("inspector-hidden", hide); $("btn-toggle-inspector").setAttribute("aria-expanded", hide ? "false" : "true");
    });
    $("project-title").addEventListener("input", function (e) { state.project.title = e.target.value; touch(); });
    $("shot-title").addEventListener("input", function (e) { if (shot()) { shot().title = e.target.value; touch(); } });
    $("shot-prompt").addEventListener("input", function (e) { if (shot()) { shot().prompt = e.target.value; touch(); renderInspector_chipsOnly(); } });
    $("shot-seconds").addEventListener("change", function (e) { if (shot()) { shot().seconds = Number(e.target.value); touch(); } });
    $("shot-frame").addEventListener("change", function (e) { if (shot()) { shot().start_frame = e.target.value || null; touch(); } });
    $("target-aspect").addEventListener("change", function (e) { state.project.aspect = e.target.value; touch(); renderFrames(); });
    $("chk-chain").addEventListener("change", function (e) { state.project.chain_last_frame = e.target.checked; touch(); });
    $("btn-opening-replace").addEventListener("click", function () { choose("start_frame", false, onOpening); });
    $("btn-opening-clear").addEventListener("click", function () { state.project.opening_frame = null; touch(); renderFrames(); });
    bindDrop($("drop-opening"), "start_frame", false, onOpening);
    bindDrop($("drop-frames"), "start_frame", true, onFrames);
    bindDrop($("drop-char"), "character", true, onCharImages);
    $("file-input").addEventListener("change", function (e) { if (picker && e.target.files.length) { run(picker.kind, e.target.files, picker.handler); } });
    $("btn-char-new").addEventListener("click", newCharacter);
    $("char-form").addEventListener("submit", saveCharacter);
    $("btn-char-delete").addEventListener("click", deleteCharacter);
    [["char-name", "name"], ["char-role", "role"], ["char-traits", "traits"]].forEach(function (pair) {
      $(pair[0]).addEventListener("input", function (e) { state.draft[pair[1]] = e.target.value; $("traits-count").textContent = state.draft.traits.length + " / 600"; previewLock(); });
    });
    window.addEventListener("hashchange", function () { showPanel(location.hash.slice(1)); });
  }
  function renderInspector_chipsOnly() { /* keep typing smooth: refresh auto-detected chips without resetting fields */
    var s = shot(); if (!s) { return; }
    Array.prototype.forEach.call($("shot-characters").querySelectorAll(".chip"), function (chip) {
      var c = state.chars.filter(function (x) { return x.name === chip.textContent; })[0]; if (!c) { return; }
      var explicit = (s.characters || []).indexOf(c.id) >= 0;
      chip.classList.toggle("is-auto", !explicit && state.project.auto_detect_characters && mentioned(s.prompt, c.name));
    });
  }

  function init() {
    wire();
    Promise.all([api("GET", "/capabilities"), api("GET", "/references"), api("GET", "/characters"), api("GET", "/project")]).then(function (r) {
      state.caps = r[0];
      state.frames = r[1].references.filter(function (x) { return x.kind === "start_frame"; });
      r[1].references.forEach(function (x) { imageMeta[x.id] = x; });
      state.chars = r[2].characters;
      var p = r[3];
      state.project = { title: p.title || "", aspect: p.aspect || "16:9", opening_frame: p.opening_frame || null, chain_last_frame: !!p.chain_last_frame,
        auto_detect_characters: p.auto_detect_characters !== false, shots: p.shots || [] };
      $("project-title").value = state.project.title;
      renderStrip(); renderInspector(); renderFrames(); renderChars(); renderPipeline();
      showPanel(location.hash.slice(1) || "storyboard");
      return compose(true);
    }).catch(function (e) { setSaveState("Offline", "is-error"); fail(e); });
  }
  init();
})();
