// Page-level design fingerprint, evaluated in the page by measure.py. Returns plain JSON.
// Captured strings (heading text, class names) are returned as data and never evaluated.
() => {
  // clientWidth leaves out a visible scrollbar, so centring matches where the layout puts content.
  // Headless launches hide scrollbars (Playwright's --hide-scrollbars), so innerWidth == clientWidth
  // and kit check can relaunch at this width; test_measure_integration guards that.
  const VW = document.documentElement.clientWidth;
  const VH = window.innerHeight;
  const round = (n) => Math.round(n * 100) / 100;
  const boxOf = (r) => ({
    x: Math.round(r.left),
    y: Math.round(r.top),
    width: Math.round(r.width),
    height: Math.round(r.height),
  });
  // The first rendered element in document order; null when none is rendered.
  const firstBox = (els) => {
    let first = null;
    for (const el of els) {
      const r = el instanceof Element ? el.getBoundingClientRect() : null;
      if (!r || r.width <= 0 || r.height <= 0) continue;
      if (first === null || (first.el.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_PRECEDING)) {
        first = { el, r };
      }
    }
    return first && boxOf(first.r);
  };
  const rgba = (c) => {
    const m = /rgba?\(([^)]+)\)/.exec(c);
    if (!m) return null;
    const p = m[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    return p.length >= 3 ? [p[0], p[1], p[2], p.length > 3 ? p[3] : 1] : null;
  };
  const hasBg = (cs) => {
    const c = rgba(cs.backgroundColor);
    return c !== null && c[3] > 0;
  };
  const clipArea = (r) => {
    const w = Math.min(r.right, VW) - Math.max(r.left, 0);
    const h = Math.min(r.bottom, VH) - Math.max(r.top, 0);
    return w > 0 && h > 0 ? w * h : 0;
  };
  const hist = (pairs, top = 8) => {
    const totals = new Map();
    let sum = 0;
    for (const [value, weight] of pairs) {
      if (weight <= 0) continue;
      totals.set(value, (totals.get(value) || 0) + weight);
      sum += weight;
    }
    return [...totals]
      .sort((a, b) => b[1] - a[1])
      .slice(0, top)
      .map(([value, w]) => ({ value, share: round(w / sum) }));
  };
  const textOf = (el) => (el.innerText || "").trim();
  const SOURCE_ELEMENTS = new Set(["script", "style", "noscript", "template"]);
  // Text a reader sees: visually-hidden copies (1px boxes) are skipped; innerText keeps them.
  const seenText = (el) => {
    let out = "";
    for (const node of el.childNodes) {
      if (node.nodeType === Node.TEXT_NODE) out += node.textContent;
      else if (node.nodeType === Node.ELEMENT_NODE) {
        if (SOURCE_ELEMENTS.has(node.localName)) continue;
        const r = node.getBoundingClientRect();
        if (r.width > 1 && r.height > 1) out += ` ${seenText(node)} `;
      }
    }
    return out;
  };
  const seenTextOf = (el) => Array.from(seenText(el).replace(/\s+/g, " ").trim()).slice(0, 80).join("");
  const best = (list, score) =>
    list.reduce((top, b) => (top === null || score(b) > score(top) ? b : top), null);
  // Fully inside the first screen: the only place a pin shows on both sides.
  const inFirstScreen = (r) => r.left >= 0 && r.top >= 0 && r.right <= VW && r.bottom <= VH;

  const boxes = [];
  for (const el of document.body ? document.body.querySelectorAll("*") : []) {
    if (SOURCE_ELEMENTS.has(el.localName)) continue;
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    if (
      cs.display === "none" ||
      cs.visibility === "hidden" ||
      cs.opacity === "0" ||
      r.width <= 0 ||
      r.height <= 0
    ) {
      continue;
    }
    boxes.push({ el, cs, r, tag: el.tagName, area: clipArea(r) });
  }
  const byEl = new Map(boxes.map((b) => [b.el, b]));

  // Type: text elements, weighted by their visible area.
  const texts = boxes.filter((b) => b.area > 0 && textOf(b.el) !== "");
  const type = {
    font_size: hist(texts.map((b) => [b.cs.fontSize, b.area])),
    line_height: hist(texts.map((b) => [b.cs.lineHeight, b.area])),
    letter_spacing: hist(texts.map((b) => [b.cs.letterSpacing, b.area])),
    font_weight: hist(texts.map((b) => [b.cs.fontWeight, b.area])),
    families: hist(texts.map((b) => [b.cs.fontFamily, b.area])),
  };

  // Palette: background colours by painted area; accent = the saturated background with the most
  // painted area (ties: more saturated).
  const SATURATED = 0.25;
  // ponytail: absolute RGB chroma under-counts deep hues: wine #3d0c11 is 49, navy #12263f is 45.
  // Upgrade path: OKLCH chroma. Real accents clear 50; a dark slate panel (rgb(21,32,35)) does not.
  const ACCENT_CHROMA = 50;
  const sat = ([r, g, b]) => {
    const max = Math.max(r, g, b);
    return max === 0 ? 0 : (max - Math.min(r, g, b)) / max;
  };
  const chroma = ([r, g, b]) => Math.max(r, g, b) - Math.min(r, g, b);
  const bgs = boxes.filter((b) => b.area > 0 && hasBg(b.cs));
  // The canvas: html's background if it has one, else body's (CSS propagates it). No box paints it.
  // ponytail: a 24x15 sample grid decides how much of the viewport it shows; a cell counts when
  // nothing hit-tested there paints except the canvas element. Upgrade path: exact box coverage.
  const root = document.documentElement;
  const canvasEl = document.body && !hasBg(getComputedStyle(root)) ? document.body : root;
  const canvasCs = getComputedStyle(canvasEl);
  const canvas = hasBg(canvasCs) ? rgba(canvasCs.backgroundColor) : null;
  // A box hides the canvas when its background is opaque enough. Body is not in `boxes`, so it is
  // looked up on its own; any body background paints the cells where it is topmost.
  // ponytail: an opaque full-viewport img/video/iframe over a coloured body still counts as canvas.
  // Replaced elements paint only through their own background-colour. Upgrade path: screenshot pixel sampling.
  const opaque = (cs) => {
    const c = rgba(cs.backgroundColor);
    return c !== null && c[3] >= 0.5;
  };
  const paintsEl = (el) => {
    const b = byEl.get(el);
    if (b) return opaque(b.cs);
    return el === document.body && hasBg(getComputedStyle(el));
  };
  const GRID_X = 24;
  const GRID_Y = 15;
  let canvasCells = 0;
  let bodyCells = 0;
  for (let i = 0; i < GRID_X; i++) {
    for (let j = 0; j < GRID_Y; j++) {
      const x = ((i + 0.5) * VW) / GRID_X;
      const y = ((j + 0.5) * VH) / GRID_Y;
      // ponytail: elementsFromPoint skips pointer-events:none, so such an overlay cannot hide the
      // canvas here. Upgrade path: coverage from `boxes` rects.
      const top = document.elementsFromPoint(x, y).find((el) => el !== canvasEl && paintsEl(el));
      if (top === undefined) canvasCells++;
      else if (top === document.body) bodyCells++;
    }
  }
  const cells = GRID_X * GRID_Y;
  const paints = [
    ...bgs.map((b) => [b.cs.backgroundColor, b.area]),
    ...(canvas ? [[canvasCs.backgroundColor, (VW * VH * canvasCells) / cells]] : []),
  ];
  // When html owns the canvas, body's background paints the cells where it is the topmost painter.
  if (canvasEl === root && bodyCells > 0) {
    paints.push([getComputedStyle(document.body).backgroundColor, (VW * VH * bodyCells) / cells]);
  }
  const accents = new Map();
  for (const [paint, area] of paints) {
    const c = rgba(paint);
    const s = sat(c);
    if (s < SATURATED || chroma(c) < ACCENT_CHROMA) continue;
    const entry = accents.get(paint) || { sat: s, area: 0 };
    entry.area += area;
    accents.set(paint, entry);
  }
  const accent = [...accents.values()].sort((a, b) => b.area - a.area || b.sat - a.sat)[0];
  const palette = {
    text: hist(texts.map((b) => [b.cs.color, b.area])),
    background: hist(paints),
    accent_share: accent ? round(Math.min(1, accent.area / (VW * VH))) : 0,
  };

  const shapes = boxes.filter((b) => b.area > 0);
  const rounded = shapes.filter((b) => b.cs.borderTopLeftRadius !== "0px");
  const radius = hist(rounded.map((b) => [b.cs.borderTopLeftRadius, b.area]));
  const shadow = hist(
    shapes.filter((b) => b.cs.boxShadow !== "none").map((b) => [b.cs.boxShadow, b.area]),
  );

  // Spacing: vertical gaps between children that overlap horizontally (stacked), plus padding.
  const gaps = [];
  const padding = [];
  for (const b of boxes) {
    for (const side of ["paddingTop", "paddingRight", "paddingBottom", "paddingLeft"]) {
      if (b.cs[side] !== "0px") padding.push([b.cs[side], 1]);
    }
    const kids = [...b.el.children].map((c) => byEl.get(c)).filter(Boolean);
    if (kids.length < 2) continue;
    kids.sort((x, y) => x.r.top - y.r.top);
    for (let i = 1; i < kids.length; i++) {
      const prev = kids[i - 1].r;
      const next = kids[i].r;
      const stacked = next.left < prev.right && prev.left < next.right;
      const gap = next.top - prev.bottom;
      if (stacked && gap >= 0) gaps.push([Math.round(gap), 1]);
    }
  }
  const spacing = { gaps: hist(gaps), padding: hist(padding) };

  // Motion: CSS transitions/animations and WAAPI, by timing signature.
  const motionCounts = new Map();
  for (const a of document.getAnimations()) {
    const t = a.effect ? a.effect.getComputedTiming() : {};
    const kind = { CSSTransition: "transition", CSSAnimation: "animation" }[a.constructor.name];
    const frames = a.effect ? a.effect.getKeyframes() : [];
    const props = [...new Set(frames.flatMap((f) => Object.keys(f)))]
      .filter((p) => !["offset", "computedOffset", "easing", "composite"].includes(p))
      .sort();
    const key = JSON.stringify([kind || "waapi", t.duration, t.delay, t.easing, props]);
    if (!motionCounts.has(key)) motionCounts.set(key, new Set());
    motionCounts.get(key).add(a.effect?.target);
  }
  const motion = [...motionCounts]
    .sort((a, b) => b[1].size - a[1].size)
    .slice(0, 20)
    .map(([key, targets]) => {
      const [kind, duration, delay, easing, props] = JSON.parse(key);
      return { kind, duration, delay, easing, props, count: targets.size, box: firstBox(targets) };
    });

  // Effects: counts behind the defaults-detected rules.
  const gradientTexts = texts.filter(
    (b) =>
      (b.cs.backgroundClip || b.cs.webkitBackgroundClip) === "text" &&
      b.cs.backgroundImage.includes("gradient"),
  );
  // Tinted: translucent, or an opaque pastel that differs from the page background. Squares
  // only: circles (avatars) and buttons are not icon tiles.
  const bodyCs = document.body ? getComputedStyle(document.body) : null;
  const pageBg = (bodyCs && hasBg(bodyCs) ? rgba(bodyCs.backgroundColor) : canvas) || [255, 255, 255, 1];
  const tinted = (c) =>
    c[3] < 1 ||
    (Math.max(...c.slice(0, 3)) >= 200 &&
      sat(c) >= 0.1 &&
      Math.hypot(...c.slice(0, 3).map((v, i) => v - pageBg[i])) > 16);
  const CONTROL = "button, input, [role=button]";
  // A percentage radius is relative to the box, so compare it in pixels.
  const radiusPx = (b) => {
    const r = b.cs.borderTopLeftRadius;
    return r.endsWith("%") ? (parseFloat(r) / 100) * b.r.width : parseFloat(r);
  };
  const tintedIconSquares = boxes.filter(
    (b) =>
      hasBg(b.cs) &&
      tinted(rgba(b.cs.backgroundColor)) &&
      Math.abs(b.r.width - b.r.height) <= 1 &&
      b.r.width >= 24 &&
      b.r.width <= 80 &&
      radiusPx(b) < b.r.width / 2 &&
      !b.el.matches(CONTROL) &&
      b.el.querySelector("svg") !== null,
  );

  // Anchors. Each is null when the page has no such element; never guessed.
  // Text anchors (heading, body) are blocks as wide as their container; their pin belongs on the
  // ink, so their box is the bounding box of their text clipped to the element (animated headings
  // park copies of their words off to the side), falling back to the element box.
  const inkRect = (b) => {
    const range = document.createRange();
    range.selectNodeContents(b.el);
    const r = range.getBoundingClientRect();
    const left = Math.max(r.left, b.r.left);
    const top = Math.max(r.top, b.r.top);
    const width = Math.min(r.right, b.r.right) - left;
    const height = Math.min(r.bottom, b.r.bottom) - top;
    return width > 0 && height > 0 ? { left, top, width, height } : b.r;
  };
  // Where an element sits: tag:nth-of-type steps from the root down; "#shadow" where a shadow
  // root's host takes over; the 32 nearest steps. A tag outside [a-z][a-z0-9-]* is written "*".
  const pathOf = (el) => {
    const steps = [];
    for (let node = el; node; ) {
      const parent = node.parentNode;
      const tag = node.tagName.toLowerCase();
      const written = /^[a-z][a-z0-9-]{0,59}$/.test(tag) ? tag : "*";
      const same = parent
        ? [...parent.children].filter((child) => {
            const name = child.tagName.toLowerCase();
            return (/^[a-z][a-z0-9-]{0,59}$/.test(name) ? name : "*") === written;
          })
        : [node];
      steps.unshift(`${written}:${same.indexOf(node) + 1}`);
      if (node.parentElement) node = node.parentElement;
      else if (parent instanceof ShadowRoot) { steps.unshift("#shadow"); node = parent.host; }
      else node = null;
    }
    return steps.length > 32 ? `#cut>${steps.slice(-31).join(">")}` : steps.join(">");
  };
  // The text fingerprint.page_text() keeps: control, format and invisible characters become
  // spaces, whitespace collapses. The anchor digest hashes that text, so the repeat check
  // compares it too. \p{C} follows the browser's Unicode version; fingerprint.py keeps a
  // character Python reads as unassigned (as U+FFFD), so labels kept apart here stay apart.
  const HIDDEN =
    /[\p{C}\ufe00-\ufe0f\u{e0100}-\u{e01ef}\u034f\u17b4\u17b5\u115f\u1160\u3164\uffa0\u2800]/gu;
  const keptText = (el) =>
    Array.from(seenText(el).replace(HIDDEN, " ").replace(/\s+/g, " ").trim())
      .slice(0, 80)
      .join("");
  // Another element with the same tag and kept text. Tags compare as names, never as CSS
  // selectors: "x:nav" is a valid tag name and an invalid selector.
  const repeatedAnchor = (el) => {
    const text = keptText(el);
    return [...document.getElementsByTagName("*")].some(
      (other) => other !== el && other.tagName === el.tagName && keptText(other) === text,
    );
  };
  const describe = (b, ink = false) =>
    b && {
      tag: b.tag.toLowerCase(),
      path: pathOf(b.el),
      text: seenTextOf(b.el),
      kept: keptText(b.el),
      ...(repeatedAnchor(b.el) ? { repeated: true } : {}),
      font_size: b.cs.fontSize,
      line_height: b.cs.lineHeight,
      letter_spacing: b.cs.letterSpacing,
      font_weight: b.cs.fontWeight,
      font_family: b.cs.fontFamily,
      color: b.cs.color,
      background: b.cs.backgroundColor,
      radius: b.cs.borderTopLeftRadius,
      padding: [b.cs.paddingTop, b.cs.paddingRight, b.cs.paddingBottom, b.cs.paddingLeft],
      box: boxOf(ink ? inkRect(b) : b.r),
    };
  // Score keys: font size or CTA background dominates, visible area breaks ties.
  const heading = best(
    boxes.filter((b) => /^H[1-6]$/.test(b.tag) && b.area > 0 && textOf(b.el) !== ""),
    (b) => parseFloat(b.cs.fontSize) * 1e9 + b.area,
  );
  // Body: the first <p> of 40+ characters fully inside the first screen and outside nav, footer,
  // dialogs and cookie banners. Only when no <p> qualifies, the first div, span, li or blockquote
  // whose own text does.
  const BODY_FALLBACK = new Set(["DIV", "SPAN", "LI", "BLOCKQUOTE"]);
  const BODY_OUTSIDE =
    '[role="navigation"], [role="contentinfo"], [role="dialog"], [role="alertdialog"], nav, footer, h1, h2, h3, h4, h5, h6, [class*="cookie" i], [id*="cookie" i]';
  const ownText = (el) =>
    [...el.childNodes]
      .filter((n) => n.nodeType === Node.TEXT_NODE)
      .map((n) => n.textContent)
      .join("")
      .replace(/\s+/g, " ")
      .trim();
  const bodyText = (b) => (b.tag === "P" ? textOf(b.el) : ownText(b.el));
  const bodyOk = (b) =>
    inFirstScreen(b.r) && bodyText(b).length >= 40 && !b.el.closest(BODY_OUTSIDE);
  const body =
    boxes.find((b) => b.tag === "P" && bodyOk(b)) ||
    boxes.find((b) => BODY_FALLBACK.has(b.tag) && bodyOk(b));
  const ctaSelector =
    'button, input[type=button], input[type=submit], a[role=button], a[class*="btn" i], a[class*="button" i]';
  const cta = best(
    boxes.filter((b) => b.area > 0 && b.el.matches(ctaSelector)),
    (b) => (hasBg(b.cs) ? 1e9 : 0) + b.area,
  );
  const nav = boxes.find((b) => b.area > 0 && b.el.matches('nav, [role="navigation"]'));

  // Sibling groups: same tag and class under one parent. Cards are picked from them below.
  const groups = new Map();
  for (const b of boxes) {
    const cls = b.el.getAttribute("class");
    if (!cls || !b.el.parentElement) continue;
    if (!groups.has(b.el.parentElement)) groups.set(b.el.parentElement, new Map());
    const siblings = groups.get(b.el.parentElement);
    const sig = `${b.tag} ${cls}`;
    if (!siblings.has(sig)) siblings.set(sig, []);
    siblings.get(sig).push(b);
  }
  // A card: a box with text or child elements, at least 120x80, fully inside the viewport (an
  // off-screen carousel slide is not on the page), never a control on its own and never part of
  // an SVG drawing (repeated <g> groups are artwork, not cards).
  const isCard = (b) =>
    b.r.width >= 120 &&
    b.r.height >= 80 &&
    b.r.left >= 0 &&
    b.r.right <= VW &&
    (textOf(b.el) !== "" || b.el.children.length > 0) &&
    !b.el.matches(CONTROL) &&
    !(b.el instanceof SVGElement);
  // A group whose first member sits fully in the first screen beats a larger one below the fold,
  // because only a visible pin counts. Then the largest group; a tie goes to the first group found.
  let repeated = null;
  let repeatedFits = false;
  for (const siblings of groups.values()) {
    for (const list of siblings.values()) {
      const cards = list.filter(isCard);
      if (cards.length < 3) continue;
      const fits = inFirstScreen(cards[0].r);
      if (
        repeated === null ||
        (fits && !repeatedFits) ||
        (fits === repeatedFits && cards.length > repeated.length)
      ) {
        repeated = cards;
        repeatedFits = fits;
      }
    }
  }

  // Page column: a box that is centred and narrower than the viewport, 100px tall or more.
  // Widths are content widths (minus horizontal padding); each one weighs its visible area and the
  // heaviest wins, widest on a tie. Null when no box qualifies: never a guess. Body text measure
  // is not used: a narrow text block would otherwise stand in for the page column.
  const COLUMN_MIN_HEIGHT = 100;
  const CENTRE_TOLERANCE = 2;
  const candidates = [];
  // body itself is a common page column (example.com) but sits outside `boxes`.
  const bodyBox = document.body && {
    el: document.body,
    cs: getComputedStyle(document.body),
    r: document.body.getBoundingClientRect(),
  };
  for (const b of bodyBox ? [bodyBox, ...boxes] : boxes) {
    b.area ??= clipArea(b.r);
    const left = b.r.left;
    const right = VW - b.r.right;
    if (b.area <= 0 || b.r.height < COLUMN_MIN_HEIGHT) continue;
    if (left <= 0 || right <= 0 || Math.abs(left - right) > CENTRE_TOLERANCE) continue;
    const padding = parseFloat(b.cs.paddingLeft) + parseFloat(b.cs.paddingRight);
    candidates.push({
      width: Math.round(b.r.width - padding),
      area: b.area,
      px: /^[\d.]+px$/.test(b.cs.maxWidth),
    });
  }
  // A column with its own px max-width beats a full-width section with gutters, which can out-area it.
  const pool = candidates.some((c) => c.px) ? candidates.filter((c) => c.px) : candidates;
  const columns = new Map();
  for (const c of pool) columns.set(c.width, (columns.get(c.width) || 0) + c.area);
  let container = null;
  for (const [width, area] of columns) {
    if (
      container === null ||
      area > columns.get(container) ||
      (area === columns.get(container) && width > container)
    ) {
      container = width;
    }
  }

  return {
    viewport: { width: VW, height: VH },
    type,
    palette,
    radius,
    rounded_boxes: rounded.length,
    shadow,
    spacing,
    container_width: container,
    motion,
    motion_types: motionCounts.size,
    effects: {
      gradient_text: gradientTexts.length,
      tinted_icon_squares: tintedIconSquares.length,
      gradient_text_box: gradientTexts.length ? boxOf(inkRect(gradientTexts[0])) : null,
      tinted_icon_square_box: tintedIconSquares.length ? boxOf(tintedIconSquares[0].r) : null,
    },
    anchors: {
      heading: describe(heading, true),
      body: describe(body, true),
      cta: describe(cta),
      nav: describe(nav),
      card: repeated === null ? null : { count: repeated.length, ...describe(repeated[0]) },
    },
  };
};
