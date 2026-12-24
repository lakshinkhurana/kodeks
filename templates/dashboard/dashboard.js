"use strict";

const heading = document.querySelector("#heading");
const filters = document.querySelector("#filters");
const results = document.querySelector("#results");
const notice = document.querySelector("#notice");
const [, owner, repo] = location.pathname.split("/").filter(Boolean);
const detail = Boolean(owner && repo);
const query = new URLSearchParams(location.search);
const graph = detail && query.get("view") === "graph";
const graphFile = graph && query.get("file");
const reviewQuery = new URLSearchParams(query);
reviewQuery.delete("view");
reviewQuery.delete("file");
const reviewHref = location.pathname + (reviewQuery.size ? "?" + reviewQuery : "");
const fullGraphQuery = new URLSearchParams(graph ? reviewQuery : undefined);
fullGraphQuery.set("view", "graph");
const fullGraphHref = location.pathname + "?" + fullGraphQuery;
let page = Math.max(1, parseInt(query.get("page"), 10) || 1);
let cursor = query.get("cursor");
let pending;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function link(label, href, className) {
  const anchor = element("a", label, className);
  anchor.href = href;
  return anchor;
}

function button(label, action, className) {
  const control = element("button", label, className);
  control.type = "button";
  control.addEventListener("click", action);
  return control;
}

function timestamp(value) {
  if (!value) return element("span", "No reviews yet");
  const date = new Date(value);
  const time = element("time", date.toLocaleString(undefined, {dateStyle:"medium",timeStyle:"short"}));
  time.dateTime = date.toISOString();
  return time;
}

async function request(url, options) {
  const response = await fetch(url, options);
  if (response.status === 401) {
    location.replace("/login");
    throw new Error("Your session expired. Returning to sign in…");
  }
  if (response.status === 429) {
    const retry = response.headers.get("Retry-After");
    const seconds = Number(retry) || Math.ceil((Date.parse(retry) - Date.now()) / 1000);
    throw new Error("GitHub rate limit reached. " + (seconds > 0 ? "Retry in " + seconds + " seconds." : "Try again later."));
  }
  if (response.status === 403 || response.status === 404) {
    throw new Error("Check your GitHub access and the Kodeks installation.");
  }
  if (!response.ok) throw new Error("The service is unavailable. Try again shortly.");
  return response.json();
}

function message(title, description, control) {
  const section = element("section", null, "message");
  section.append(element("h2", title), element("p", description), control);
  results.append(section);
}

function repositories(repos) {
  if (!repos.length) {
    message("No repositories yet", "Install Kodeks on a GitHub repository to start reviewing pull requests.",
      link("Install Kodeks ↗", "https://github.com/apps/kodeksByLakshin", "primary"));
    return;
  }
  const toolbar = element("div", null, "repo-toolbar");
  const searchLabel = element("label", "Find a repository");
  const search = element("input");
  search.type = "search";
  search.placeholder = "Owner or repository";
  search.value = query.get("q") || "";
  searchLabel.append(search);

  const sortLabel = element("label", "Sort by");
  const sort = element("select");
  for (const [value, label] of [["name", "Name"], ["open", "Most open fixes"], ["recent", "Last reviewed"]]) {
    const option = element("option", label);
    option.value = value;
    sort.append(option);
  }
  sort.value = query.get("sort") || "name";
  if (sort.selectedIndex < 0) sort.value = "name";
  sortLabel.append(sort);
  toolbar.append(searchLabel, sortLabel);

  const feedback = element("p", null, "repo-status");
  feedback.setAttribute("role", "status");
  const list = element("div", null, "repo-list");
  const columns = element("div", null, "column-labels");
  columns.append(element("span", "Repository"), element("span", "Open fixes"), element("span", "Last review"));
  results.append(toolbar, feedback, list);

  const names = new Intl.Collator(undefined, {sensitivity:"base"});
  const compareName = (a, b) => names.compare(a.full_name, b.full_name);
  const reviewTime = item => item.last_review_at ? Date.parse(item.last_review_at) : -Infinity;
  const compare = {
    name: compareName,
    open: (a, b) => b.open_count - a.open_count || compareName(a, b),
    recent: (a, b) => {
      const first = reviewTime(a);
      const second = reviewTime(b);
      return first === second ? compareName(a, b) : second - first;
    }
  };

  function render() {
    const term = search.value.trim().toLowerCase().replace(/\s*\/\s*/g, "/");
    const matching = repos.filter(item => item.full_name.toLowerCase().includes(term)).sort(compare[sort.value]);
    feedback.textContent = matching.length + " of " + repos.length + (repos.length === 1 ? " repository" : " repositories");
    if (!matching.length) {
      const empty = element("section", null, "message");
      empty.append(element("h2", "No matching repositories"),
        element("p", "Try a different owner or repository name."),
        button("Reset filters", () => {
          search.value = "";
          sort.value = "name";
          update();
          search.focus();
        }));
      list.replaceChildren(empty);
      return;
    }
    list.replaceChildren(columns);
    for (const item of matching) list.append(repositoryRow(item));
  }

  function update() {
    const url = new URL(location.href);
    if (search.value.trim()) url.searchParams.set("q", search.value.trim());
    else url.searchParams.delete("q");
    if (sort.value !== "name") url.searchParams.set("sort", sort.value);
    else url.searchParams.delete("sort");
    history.replaceState(history.state, "", url);
    render();
  }

  search.addEventListener("input", update);
  sort.addEventListener("change", update);
  render();
}

function repositoryRow({full_name, open_count, last_review_at}) {
  const [org, name] = full_name.split("/");
  const row = link("", "/dashboard/" + encodeURIComponent(org) + "/" + encodeURIComponent(name), "repo");
  const title = element("span", null, "repo-name");
  title.append(element("span", org + " / ", "owner"), name);
  const count = element("span", open_count, open_count ? "count active" : "count");
  count.append(element("span", open_count === 1 ? " open fix" : " open fixes", "mobile"));
  const reviewed = element("span", null, "date");
  if (last_review_at) reviewed.append(element("span", "Reviewed ", "mobile"));
  reviewed.append(timestamp(last_review_at));
  row.setAttribute("aria-label", full_name + ", " + count.textContent + ", " + reviewed.textContent);
  row.append(title, count, reviewed, element("span", "→", "arrow"));
  return row;
}

function patchView(patch) {
  const details = element("details");
  details.open = true;
  const pre = element("pre");
  pre.tabIndex = 0;
  pre.setAttribute("aria-label", "Suggested patch");
  const code = element("code");
  for (const line of patch.trimEnd().split("\n")) {
    let style;
    if (line.startsWith("@@")) style = "hunk";
    else if (line.startsWith("+")) style = "add";
    else if (line.startsWith("-")) style = "remove";
    code.append(element("span", line, style));
  }
  pre.append(code);
  details.append(element("summary", "Suggested patch"), pre);
  return details;
}

async function updateStatus(article, id, status) {
  const error = article.querySelector(".failure");
  error.textContent = "";
  const current = document.activeElement;
  const buttons = document.querySelectorAll("#results button");
  filters.inert = true;
  for (const control of buttons) control.disabled = true;
  try {
    await request("/api/suggestions/" + encodeURIComponent(id), {
      method:"PATCH",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({status})
    });
    await load(id);
  } catch (exception) {
    error.textContent = "Couldn’t update this suggestion. " + exception.message;
  } finally {
    filters.inert = false;
    for (const control of buttons) control.disabled = false;
    if (article.isConnected) current.focus();
  }
}

function suggestion(item) {
  const article = element("article");
  article.id = "suggestion-" + item.id;
  article.tabIndex = -1;
  const meta = element("div", null, "meta");
  meta.append(element("span", item.severity, "tag " + item.severity),
    element("span", item.status, "state " + item.status), timestamp(item.created_at));
  article.append(meta, element("h3", item.title));
  if (item.file_path) {
    let path = item.file_path;
    if (item.line_start) path += ":" + item.line_start;
    if (item.line_end && item.line_end !== item.line_start) path += "–" + item.line_end;
    article.append(element("p", path, "path"));
  }
  if (item.explanation !== item.title) article.append(element("p", item.explanation, "explanation"));
  if (item.suggested_patch) article.append(patchView(item.suggested_patch));
  const actions = element("div", null, "actions");
  if (/^https:\/\/github\.com\//i.test(item.comment_url)) {
    const github = link("View on GitHub ↗", item.comment_url, "external");
    github.target = "_blank";
    github.rel = "noopener noreferrer";
    actions.append(github);
  }
  if (item.file_path?.endsWith(".py")) {
    const params = parameters(cursor, page);
    params.set("view", "graph");
    params.set("file", item.file_path);
    actions.append(link("View in graph", "?" + params, "external"));
  }
  if (item.status === "open") {
    actions.append(button("Mark applied", () => updateStatus(article, item.id, "applied"), "primary"),
      button("Dismiss", () => updateStatus(article, item.id, "dismissed")));
  } else {
    actions.append(button("Reopen", () => updateStatus(article, item.id, "open")));
  }
  const error = element("p", null, "failure");
  error.setAttribute("role", "alert");
  article.append(actions, error);
  return article;
}

function parameters(anchor, number = 1) {
  const params = new URLSearchParams();
  for (const [key, value] of new FormData(filters)) {
    if (value) params.set(key, value);
  }
  if (anchor) params.set("cursor", anchor);
  else if (number > 1) params.set("page", number);
  return params;
}

function suggestions({items, total, previous_cursor, next_cursor}) {
  if (!items.length) {
    if (parameters().size || page > 1) {
      message("No matching suggestions", "Try a different status or severity.", link("Show all suggestions", location.pathname, "primary"));
    } else {
      message("No suggestions yet", "Suggestions will appear here after Kodeks posts a review with findings.",
        link("Back to repositories", "/dashboard", "primary"));
    }
    return;
  }
  notice.textContent = total + (total === 1 ? " suggestion" : " suggestions");
  const groups = new Map();
  for (const item of items) {
    if (!groups.has(item.pr_number)) {
      const group = element("section", null, "group");
      group.append(element("h2", "Pull request #" + item.pr_number));
      groups.set(item.pr_number, group);
      results.append(group);
    }
    groups.get(item.pr_number).append(suggestion(item));
  }
  if (previous_cursor || next_cursor) {
    const nav = element("nav");
    nav.setAttribute("aria-label", "Suggestion pages");
    nav.append(previous_cursor ? link("← Previous", "?" + parameters(previous_cursor)) : element("span"),
      next_cursor ? link("Next →", "?" + parameters(next_cursor)) : element("span"));
    results.append(nav);
  }
}

async function load(focusId) {
  pending?.abort();
  pending = new AbortController();
  const {signal} = pending;
  const resource = graph ? "function graph" : detail ? "suggestions" : "repositories";
  notice.textContent = "Loading " + resource + "…";
  results.setAttribute("aria-busy", "true");
  results.inert = true;
  try {
    let url = "/api/repos";
    if (graph) {
      url += "/" + owner + "/" + repo + "/graph";
    } else if (detail) {
      const params = parameters(cursor, page);
      history.replaceState(null, "", location.pathname + (params.size ? "?" + params : ""));
      params.set("per_page", "30");
      url += "/" + owner + "/" + repo + "/suggestions?" + params;
    }
    const data = await request(url, {signal});
    if (signal.aborted) return;
    if (detail && !graph && !data.items.length && (cursor || page > 1)) {
      page = cursor?.startsWith("previous:") ? 1 : Math.max(1, Math.ceil(data.total / data.per_page));
      cursor = null;
      return load(focusId);
    }
    results.replaceChildren();
    notice.textContent = "";
    if (graph) {
      const {renderGraph} = await import("/dashboard-assets/graph.js");
      renderGraph(results, data, owner, repo, {file:graphFile, clearHref:fullGraphHref});
    } else if (detail) {
      suggestions(data);
    } else {
      repositories(data.repos);
    }
  } catch (error) {
    if (signal.aborted) return;
    results.replaceChildren();
    notice.textContent = "";
    message("Couldn’t load " + resource, error.message, button("Try again", () => load(), "primary"));
    results.firstElementChild.setAttribute("role", "alert");
  } finally {
    if (!signal.aborted) {
      results.removeAttribute("aria-busy");
      results.inert = false;
      if (focusId) (document.getElementById("suggestion-" + focusId) || heading).focus();
    }
  }
}

if (detail) {
  const name = decodeURIComponent(owner) + " / " + decodeURIComponent(repo);
  document.title = name + " · Kodeks";
  heading.textContent = name;
  document.querySelector("#back").hidden = false;
  document.querySelector("#views").hidden = false;
  document.querySelector("#fixes-view").href = graph ? reviewHref : location.pathname;
  document.querySelector("#graph-view").href = fullGraphHref;
  document.querySelector(graph ? "#graph-view" : "#fixes-view").setAttribute("aria-current", "page");
  filters.hidden = graph;
  for (const select of filters.querySelectorAll("select")) {
    select.value = query.get(select.name) || "";
    if (select.selectedIndex < 0) select.value = "";
  }
  function filter() {
    page = 1;
    cursor = null;
    load();
  }
  filters.addEventListener("change", filter);
  filters.addEventListener("reset", () => setTimeout(filter, 0));
}
window.addEventListener("pageshow", event => {
  if (event.persisted) location.reload();
});
request("/api/session").then(({login}) => {
  document.querySelector("#login").textContent = "@" + login;
}).catch(() => {});
load();
