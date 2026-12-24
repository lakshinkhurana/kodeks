function el(tag, text, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function control(text, action, label = text) {
  const button = el("button", text);
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.onclick = action;
  return button;
}

function network(data) {
  const nodes = data.nodes.map((node, i) => {
    const radius = 32 * Math.sqrt(i);
    const angle = i * 2.4;
    return {...node, x: radius * Math.cos(angle) * 1.6, y: radius * Math.sin(angle),
      callers: new Set(), calls: new Set(), vx: 0, vy: 0};
  });
  const byId = new Map(nodes.map(node => [node.id, node]));
  const edges = data.edges.map(edge => {
    const from = byId.get(edge.source);
    const to = byId.get(edge.target);
    from.calls.add(to);
    to.callers.add(from);
    return {from, to};
  });
  for (const node of nodes) {
    node.degree = node.calls.size + node.callers.size;
    node.radius = 2 + Math.min(6, Math.sqrt(node.degree) * 1.3);
  }
  return {nodes, edges};
}

// Limit repulsion to neighboring cells so large snapshots avoid all-pairs work.
function nearPairs(nodes, range, visit) {
  const grid = new Map();
  for (const node of nodes) {
    const col = Math.floor(node.x / range);
    const row = Math.floor(node.y / range);
    for (let y = row - 1; y <= row + 1; y++) {
      for (let x = col - 1; x <= col + 1; x++) {
        const cell = grid.get(y * 65536 + x);
        if (!cell) continue;
        for (const other of cell) {
          const dx = node.x - other.x;
          const dy = node.y - other.y;
          const squared = dx * dx + dy * dy;
          if (squared < range * range) visit(node, other, dx, dy, Math.sqrt(squared));
        }
      }
    }
    const key = row * 65536 + col;
    if (!grid.has(key)) grid.set(key, []);
    grid.get(key).push(node);
  }
}

function relax(nodes, edges, heat) {
  nearPairs(nodes, 175, (node, other, dx, dy, distance) => {
    distance = Math.max(1, distance);
    const force = Math.min(8, (175 - distance) * 3 / distance) / distance;
    node.vx += dx * force;
    node.vy += dy * force;
    other.vx -= dx * force;
    other.vy -= dy * force;
  });
  for (const {from, to} of edges) {
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const distance = Math.max(1, Math.hypot(dx, dy));
    const pull = (distance - 25) * .33 / (distance * Math.sqrt(Math.max(from.degree, to.degree)));
    from.vx += dx * pull;
    from.vy += dy * pull;
    to.vx -= dx * pull;
    to.vy -= dy * pull;
  }
  for (const node of nodes) {
    node.vx = (node.vx - node.x * .0015) * .64;
    node.vy = (node.vy - node.y * .007) * .64;
    const step = Math.min(1, 18 / Math.max(1, Math.hypot(node.vx, node.vy))) * heat;
    node.x += step * node.vx;
    node.y += step * node.vy;
  }
}

// A drag keeps the grabbed node pinned while every link responds to its own strain.
export function startDrag(root, visible, clearance = 28) {
  const group = new Set([root]);
  for (const node of group) {
    for (const other of node.calls) group.add(other);
    for (const other of node.callers) group.add(other);
  }
  const nodes = visible || [...group];
  const reach = Math.min(64, 1280 / Math.sqrt(nodes.length));
  clearance = Math.min(clearance, reach / 2);
  const links = [];
  for (const node of nodes) {
    node.x0 = node.x;
    node.y0 = node.y;
    node.vx = node.vy = 0;
    node.mass = Math.max(1, (node.calls.size + node.callers.size) / 3);
    for (const other of node.calls) {
      if (other === node) continue;
      links.push({a:node, b:other, length:Math.hypot(node.x - other.x, node.y - other.y)});
    }
  }

  let idle = 0;
  return {
    move(dx, dy) {
      root.x += dx;
      root.y += dy;
      idle = 0;
    },
    tick() {
      if (idle >= 90) return false;
      for (const {a,b,length} of links) {
        const dx = b.x - a.x, dy = b.y - a.y;
        const distance = Math.max(1, Math.hypot(dx,dy));
        const pull = .13 * (distance - length) / distance;
        const fx = dx * pull + .042 * (dx - (b.x0 - a.x0));
        const fy = dy * pull + .042 * (dy - (b.y0 - a.y0));
        a.vx += fx / a.mass;
        a.vy += fy / a.mass;
        b.vx -= fx / b.mass;
        b.vy -= fy / b.mass;
      }
      let moving = false;
      const heat = Math.min(1, (90 - idle++) / 40);
      for (const node of nodes) {
        if (node === root) {
          node.vx = node.vy = 0;
          continue;
        }
        node.vx = (node.vx + (node.x0 - node.x) * .023) * .73;
        node.vy = (node.vy + (node.y0 - node.y) * .023) * .73;
        const speed = Math.hypot(node.vx, node.vy);
        const step = heat * Math.min(1, 22 / Math.max(1, speed));
        node.x += step * node.vx;
        node.y += step * node.vy;
        if (speed > .025) moving = true;
      }
      // A neighboring cluster can yield without dragging the rest of the canvas.
      nearPairs(nodes, reach, (a,b,dx,dy,distance) => {
        if (!group.has(a) && !group.has(b)) return;
        const ox = a.x0 - b.x0, oy = a.y0 - b.y0;
        const gap = Math.max(clearance, Math.min(reach, Math.sqrt(ox * ox + oy * oy)));
        if (distance >= gap) return;
        group.add(a);
        group.add(b);
        if (!distance) {dx = 1; distance = 1;}
        const push = Math.max(clearance - distance, (gap - distance) * .25 * heat) / distance;
        const share = a === root ? 0 : b === root ? 1 : .5;
        a.x += dx * push * share;
        a.y += dy * push * share;
        b.x -= dx * push * (1 - share);
        b.y -= dy * push * (1 - share);
        if (push * distance > .025) moving = true;
      });
      return moving && idle < 90;
    }
  };
}

export function renderGraph(root, data, owner, repo, {file, clearHref} = {}) {
  let clearFilter;
  if (file) {
    clearFilter = el("a", "Clear file filter");
    clearFilter.href = clearHref;
    if (!data.nodes.some(node => node.file === file)) {
      const empty = el("section", "", "message");
      const reason = data.commit_sha
        ? "No functions were found for this path in the indexed snapshot."
        : "There is no indexed snapshot available yet.";
      empty.append(el("h2", "File not indexed"), el("p", file + " — " + reason), clearFilter);
      root.append(empty);
      return;
    }
  }
  if (!data.nodes.length) {
    const empty = el("section", "", "message");
    empty.append(el("h2", data.commit_sha ? "No Python functions found" : "No index available yet"),
      el("p", "Kodeks indexes Python functions when you push to the default branch or open a Python pull request."));
    root.append(empty);
    return;
  }
  const {nodes, edges} = network(data);
  const ranked = [...nodes].sort((a, b) => b.degree - a.degree || a.id.localeCompare(b.id));
  const listed = file ? ranked.filter(node => node.file === file) : ranked;
  const layout = el("section", "", "graph");
  const stage = el("div", "", "graph-stage");
  const canvas = el("canvas");
  canvas.tabIndex = 0;
  canvas.setAttribute("aria-label", "Function graph. Arrow keys pan, plus and minus zoom. Search to select a function.");
  const context = canvas.getContext("2d");
  const tools = el("div", "", "graph-controls");
  const sidebar = el("div", "", "graph-panel");
  const search = el("input");
  search.type = "search";
  search.placeholder = file ? "Find a function in this file" : "Find a function or file";
  search.setAttribute("aria-label", search.placeholder);
  const panel = el("div", "", "graph-info");
  const stats = el("div", "Arranging functions…", "graph-stats");
  const isolated = nodes.filter(node => !node.degree);
  const connected = nodes.filter(node => node.degree);
  const toggle = control("Isolated · " + isolated.length, () => {
    showIsolated = !showIsolated;
    if (!showIsolated && selected && !selected.degree) select(null);
    updateVisible();
    fit();
  }, "Show isolated functions");
  toggle.className = "graph-isolated";
  toggle.hidden = !isolated.length || !connected.length;
  const close = control("×", () => {select(null); canvas.focus();}, "Close function panel");
  close.className = "graph-close";
  close.hidden = panel.hidden = true;
  stats.title = "Commit " + data.commit_sha.slice(0, 7);
  sidebar.append(search, close, panel);
  tools.append(control("−", () => zoom(.75), "Zoom out"), control("+", () => zoom(1.33), "Zoom in"),
    control("Fit", fit, "Fit graph"));
  stage.append(canvas, tools, stats, toggle);
  layout.append(stage, sidebar);
  root.append(layout);
  if (data.truncated) root.append(el("p", "Showing a limited snapshot of this large repository.", "graph-note"));

  let width, height, scale, fitScale, left, top, drag, hover, selected;
  let visible, showIsolated = !connected.length;
  const portrait = () => width < height - 80;
  const axisX = node => portrait() ? node.y : node.x;
  const axisY = node => portrait() ? node.x : node.y;
  const screenX = node => left + axisX(node) * scale;
  const screenY = node => top + axisY(node) * scale;
  const size = node => Math.max(1.7, node.radius * Math.min(1.6, Math.sqrt(scale)));

  function updateVisible() {
    visible = showIsolated ? nodes : connected;
    toggle.setAttribute("aria-pressed", String(showIsolated));
    stats.textContent = visible.length + " functions · " + edges.length + " links";
  }
  function fit() {
    const xs = visible.map(axisX);
    const ys = visible.map(axisY);
    const minX = Math.min(...xs), maxX = Math.max(...xs);
    const minY = Math.min(...ys), maxY = Math.max(...ys);
    scale = fitScale = Math.min(2, Math.max(1, width - 68) / Math.max(1, maxX - minX),
      Math.max(1, height - 150) / Math.max(1, maxY - minY));
    left = (width - (minX + maxX) * scale) / 2;
    top = (height - (minY + maxY) * scale) / 2;
    draw();
  }

  function zoom(factor, x = width / 2, y = height / 2) {
    const next = Math.min(6, Math.max(fitScale / 3, scale * factor));
    left = x + (left - x) * next / scale;
    top = y + (top - y) * next / scale;
    scale = next;
    draw();
  }

  function draw() {
    const focus = drag?.node || hover || selected;
    const related = focus && new Set([...focus.calls, ...focus.callers]);
    context.clearRect(0, 0, width, height);
    function link(from, to) {
      const x = screenX(to), y = screenY(to);
      if (from === to) {
        const r = size(to);
        context.moveTo(x + 2 * r, y - r);
        context.arc(x + r, y - r, r, 0, 2 * Math.PI);
      } else {
        context.moveTo(screenX(from), screenY(from));
        context.lineTo(x, y);
      }
    }
    context.lineWidth = .75;
    context.strokeStyle = focus ? "#20242d" : "#3c424e";
    context.beginPath();
    for (const {from,to} of edges) {
      if (from !== focus && to !== focus) link(from,to);
    }
    context.stroke();
    if (focus) {
      context.lineWidth = 1.2;
      context.strokeStyle = "#80caff";
      context.beginPath();
      for (const caller of focus.callers) link(caller,focus);
      context.stroke();
      context.strokeStyle = "#c3df53";
      context.beginPath();
      for (const callee of focus.calls) link(focus,callee);
      context.stroke();
    }

    const dots = [];
    for (const node of visible) {
      const x = screenX(node), y = screenY(node), r = size(node);
      if (x < -r || x > width + r || y < -r || y > height + r) continue;
      dots.push({x,y,r});
      context.fillStyle = node === focus ? "#d4ff00" : related?.has(node) ? "#f0f4fa" :
        focus ? "#393e49" : node.degree > 3 ? "#dae0ed" : node.degree ? "#9ca6b6" : "#646c7d";
      if (node === focus) {
        context.beginPath();
        context.arc(x, y, r + 7, 0, Math.PI * 2);
        context.fillStyle = "#d4ff0026";
        context.fill();
        context.fillStyle = "#d4ff00";
      }
      context.beginPath();
      context.arc(x, y, r, 0, Math.PI * 2);
      context.fill();
    }

    context.font = "12px Geist, system-ui, sans-serif";
    context.textAlign = "center";
    const labels = [];
    const candidates = drag?.node && drag.moved ? [focus] : focus ? [focus, ...related] : ranked;
    const detail = Math.max(0, Math.log2(scale / fitScale));
    const budget = (width < 550 ? 2 : 4) + detail * 8;
    for (const node of candidates) {
      if (labels.length >= (focus ? 12 : Math.min(36, budget))) break;
      if (!showIsolated && !node.degree) continue;
      const cx = screenX(node), cy = screenY(node);
      if (cx < 0 || cx > width || cy < 0 || cy > height) continue;
      const text = node.name.length > 28 ? node.name.slice(0, 26) + "…" : node.name;
      const half = context.measureText(text).width / 2 + 5;
      const x = Math.max(half, Math.min(width - half, cx));
      const offset = size(node) + 12;
      const y = [cy + offset, cy - offset].find(y => {
        if (y < 11 || y > height - 11) return false;
        if (labels.some(box => Math.abs(box.x - x) < box.half + half && Math.abs(box.y - y) < 18)) return false;
        return node === focus || !dots.some(dot => Math.abs(dot.x - x) < half + dot.r && Math.abs(dot.y - y) < 8 + dot.r);
      });
      if (y === undefined) continue;
      context.globalAlpha = focus ? 1 : Math.min(1, budget - labels.length) * Math.min(1, .78 + detail * .2);
      context.fillStyle = node === focus ? "#d4ff00" : focus ? "#dce3ef" : "#c2cad9";
      context.shadowColor = "#08090d";
      context.shadowBlur = 4;
      context.fillText(text, x, y + 4);
      labels.push({x, y, half});
    }
    context.shadowBlur = 0;
    context.globalAlpha = 1;
  }

  function list(title, collection) {
    const group = el("section");
    group.append(el("h3", title + " · " + collection.size));
    for (const node of collection) {
      const item = control(node.qualname, () => select(node, true), node.id);
      item.append(el("small", node.file + ":" + node.line));
      group.append(item);
    }
    panel.append(group);
  }

  function select(node, center = false) {
    selected = node;
    hover = null;
    search.value = "";
    panel.replaceChildren();
    close.hidden = panel.hidden = !node;
    if (node) {
      if (!node.degree && !showIsolated) {
        showIsolated = true;
        updateVisible();
      }
      const dock = sidebar.offsetWidth < width / 2 ? sidebar.offsetWidth + 24 : 0;
      if (center || (dock && screenX(node) < dock + 30)) {
        if (center) scale = Math.max(1, scale);
        left = (width + dock) / 2 - axisX(node) * scale;
        top = height / 2 - axisY(node) * scale;
      }
      const source = el("a", node.file + ":" + node.line + " ↗");
      source.href = "https://github.com/" + owner + "/" + repo + "/blob/" + encodeURIComponent(data.commit_sha)
        + "/" + node.file.split("/").map(encodeURIComponent).join("/") + "#L" + node.line;
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      panel.append(control(file ? "← File functions" : "← All functions", showList));
      if (file) panel.append(clearFilter);
      panel.append(el("h2", node.qualname));
      if (node.file) panel.append(source);
      list("Called by", node.callers);
      list("Calls", node.calls);
    }
    panel.scrollTop = 0;
    draw();
  }

  function showList() {
    const term = search.value.trim().toLowerCase();
    selected = hover = null;
    close.hidden = panel.hidden = false;
    panel.replaceChildren();
    if (file) panel.append(el("h2", file), clearFilter);
    const matches = listed.filter(node => (file ? node.id : node.id + " " + node.file).toLowerCase().includes(term));
    list(term ? "Matches" : "Functions", new Set(matches));
    if (!matches.length) panel.append(el("p", "No matching functions."));
    panel.scrollTop = 0;
    draw();
  }
  search.oninput = showList;
  search.onfocus = showList;
  search.onclick = () => {if (panel.hidden || selected) showList();};
  search.onkeydown = event => {
    if (event.key === "Enter" && !selected) panel.querySelector("button")?.click();
  };
  sidebar.onkeydown = event => {
    if (event.key === "Escape") {
      event.preventDefault();
      select(null);
      canvas.focus();
    }
  };

  let motion, animating = false;
  function animate() {
    if (!layout.isConnected) return;
    animating = motion.tick();
    draw();
    if (animating) requestAnimationFrame(animate);
  }

  function hit(x, y) {
    let closest, distance = Infinity;
    for (const node of visible) {
      const delta = Math.hypot(x - screenX(node), y - screenY(node));
      if (delta < distance && delta <= size(node) + 7) {
        closest = node;
        distance = delta;
      }
    }
    return closest;
  }
  canvas.onpointerdown = event => {
    if (drag || event.button !== 0) return;
    hover = null;
    canvas.setPointerCapture(event.pointerId);
    const x = event.offsetX, y = event.offsetY;
    drag = {id:event.pointerId, x, y, node:hit(x, y), moved:false};
  };
  canvas.onpointermove = event => {
    if (!drag) {
      const node = hit(event.offsetX, event.offsetY);
      if (hover !== node) {
        hover = node;
        canvas.classList.toggle("pointing", Boolean(node));
        draw();
      }
      return;
    }
    if (event.pointerId !== drag.id) return;
    const dx = event.offsetX - drag.x, dy = event.offsetY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    if (drag.node) {
      if (!drag.moved) motion = startDrag(drag.node, visible, Math.min(38, Math.max(28, 10 / scale)));
      if (portrait()) motion.move(dy / scale, dx / scale);
      else motion.move(dx / scale, dy / scale);
      if (!animating) {
        animating = true;
        requestAnimationFrame(animate);
      }
    } else {
      left += dx;
      top += dy;
      draw();
    }
    drag.moved = true;
    drag.x = event.offsetX;
    drag.y = event.offsetY;
  };
  canvas.onpointerup = event => {
    if (event.pointerId !== drag?.id) return;
    const {moved, node} = drag;
    drag = null;
    hover = null;
    if (!moved) select(node);
    else draw();
  };
  canvas.onlostpointercapture = () => {
    if (drag) {
      drag = hover = null;
      draw();
    }
  };
  canvas.onpointerleave = () => { hover = null; draw(); };
  canvas.addEventListener("wheel", event => {
    event.preventDefault();
    zoom(Math.exp(-event.deltaY * .0016), event.offsetX, event.offsetY);
  }, {passive:false});
  canvas.onkeydown = event => {
    if (event.key === "Escape") select(null);
    else if (event.key === "+" || event.key === "=") zoom(1.3);
    else if (event.key === "-") zoom(.77);
    else if (event.key === "Home") fit();
    else {
      const move = {ArrowUp:[0,40], ArrowDown:[0,-40], ArrowLeft:[40,0], ArrowRight:[-40,0]}[event.key];
      if (!move) return;
      left += move[0];
      top += move[1];
      draw();
    }
    event.preventDefault();
  };

  layout.inert = true;
  const iterations = Math.max(100, Math.min(320, Math.ceil(68000 / nodes.length)));
  let iteration = 0;
  function settle() {
    if (!layout.isConnected) return;
    const deadline = performance.now() + 8;
    while (iteration < iterations && performance.now() < deadline) {
      relax(nodes, edges, Math.min(1, (iterations - iteration++) / 65));
    }
    if (iteration < iterations) requestAnimationFrame(settle);
    else {
      updateVisible();
      fit();
      if (file) showList();
      layout.inert = false;
    }
  }
  const resize = new ResizeObserver(() => {
    width = stage.clientWidth;
    height = stage.clientHeight;
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    if (!iteration) settle();
    else if (iteration === iterations) fit();
  });
  resize.observe(stage);
}
