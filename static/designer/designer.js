"use strict";
var SignOpsDesigner = (() => {
  var __defProp = Object.defineProperty;
  var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
  var __getOwnPropNames = Object.getOwnPropertyNames;
  var __hasOwnProp = Object.prototype.hasOwnProperty;
  var __export = (target, all) => {
    for (var name in all)
      __defProp(target, name, { get: all[name], enumerable: true });
  };
  var __copyProps = (to, from, except, desc) => {
    if (from && typeof from === "object" || typeof from === "function") {
      for (let key of __getOwnPropNames(from))
        if (!__hasOwnProp.call(to, key) && key !== except)
          __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
    }
    return to;
  };
  var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);

  // src/index.ts
  var index_exports = {};
  __export(index_exports, {
    SAMPLE_BRAND: () => SAMPLE_BRAND,
    SAMPLE_PERSON: () => SAMPLE_PERSON,
    STARTERS: () => STARTERS,
    blankDocument: () => blankDocument,
    checkDeliverability: () => checkDeliverability,
    cloneDocument: () => cloneDocument,
    fieldCatalog: () => fieldCatalog,
    galleryDocuments: () => galleryDocuments,
    isDarkLogoOnTransparent: () => isDarkLogoOnTransparent,
    loadDocument: () => loadDocument,
    mountDesigner: () => mountDesigner,
    renderSignature: () => renderSignature,
    sanitizeHtml: () => sanitizeHtml,
    saveDocument: () => saveDocument,
    starterById: () => starterById
  });

  // src/model/ids.ts
  var seq = 0;
  function newId(prefix = "b") {
    seq += 1;
    return `${prefix}_${seq.toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
  }

  // src/model/style.ts
  var DEFAULT_STYLE = {
    color: "ink",
    font: "brand",
    fontSize: 13,
    fontWeight: 400,
    lineHeight: 1.4,
    letterSpacing: 0,
    align: "left",
    bold: false,
    paddingY: 2,
    link: ""
  };
  var DEFAULT_SPACING = { padding: 0, margin: 0 };
  var DEFAULT_VISIBILITY = { hideOnReply: false, hideOnMobile: false };
  function defaultStyle(overrides = {}) {
    const next = { ...DEFAULT_STYLE, ...overrides };
    if (overrides.bold === true && overrides.fontWeight === void 0) next.fontWeight = 700;
    if (overrides.fontWeight !== void 0) next.bold = overrides.fontWeight >= 600;
    return next;
  }
  function defaultSpacing(overrides = {}) {
    return { ...DEFAULT_SPACING, ...overrides };
  }
  function defaultVisibility(overrides = {}) {
    return { ...DEFAULT_VISIBILITY, ...overrides };
  }
  function isBrandColor(value) {
    return value === "primary" || value === "accent" || value === "ink" || value === "muted";
  }
  function isHexColor(value) {
    return typeof value === "string" && /^#[0-9A-Fa-f]{6}$/.test(value);
  }
  function isStyleColor(value) {
    return isBrandColor(value) || isHexColor(value);
  }
  function isBrandFont(value) {
    return value === "brand" || value === "arial" || value === "georgia";
  }
  function isAlign(value) {
    return value === "left" || value === "center" || value === "right";
  }
  function isVAlign(value) {
    return value === "top" || value === "middle" || value === "bottom";
  }
  function isImageSource(value) {
    return value === "brand" || value === "person" || value === "custom";
  }
  function isLabelStyle(value) {
    return value === "none" || value === "short" || value === "full";
  }
  function isLineStyle(value) {
    return value === "solid" || value === "dashed" || value === "dotted";
  }
  function clampInt(value, min, max, fallback) {
    if (typeof value !== "number" || !Number.isFinite(value)) return fallback;
    return Math.min(max, Math.max(min, Math.round(value)));
  }
  function clampNumber(value, min, max, fallback) {
    if (typeof value !== "number" || !Number.isFinite(value)) return fallback;
    return Math.min(max, Math.max(min, value));
  }
  function safeHexOrEmpty(value) {
    return typeof value === "string" && /^#[0-9A-Fa-f]{6}$/.test(value) ? value : "";
  }

  // src/model/layout.ts
  var WIDTH_PRESETS = {
    "1": [100],
    "1:1": [50, 50],
    "1:2": [33, 67],
    "2:1": [67, 33],
    "1:1:1": [34, 33, 33],
    "1:1:1:1": [25, 25, 25, 25]
  };
  function normalizeWidths(widths) {
    const count = Math.min(4, Math.max(1, widths.length));
    const sliced = widths.slice(0, count).map((width) => Number.isFinite(width) ? Math.max(8, width) : 100 / count);
    const total = sliced.reduce((sum, width) => sum + width, 0) || count;
    const scaled = sliced.map((width) => Math.round(width / total * 100));
    const drift = 100 - scaled.reduce((sum, width) => sum + width, 0);
    scaled[scaled.length - 1] = (scaled[scaled.length - 1] ?? 0) + drift;
    return scaled;
  }
  function createColumn(blocks = [], width = 100) {
    return {
      id: newId("col"),
      width,
      blocks,
      spacing: defaultSpacing(),
      background: "",
      borderWidth: 0,
      borderColor: "",
      valign: "top"
    };
  }
  function createRow(columns, valign = "top") {
    const widths = normalizeWidths(columns.map((column) => column.width));
    return {
      id: newId("row"),
      columns: columns.map((column, index) => ({ ...column, width: widths[index] ?? column.width })),
      valign,
      gap: 12,
      spacing: defaultSpacing(),
      background: "",
      borderWidth: 0,
      borderColor: "",
      visibility: defaultVisibility()
    };
  }
  function rowFromBlocks(blocks) {
    return createRow([createColumn(blocks, 100)]);
  }
  function applyWidthPreset(row, preset) {
    const widths = WIDTH_PRESETS[preset];
    const columns = widths.map((width, index) => {
      const existing = row.columns[index];
      if (existing) return { ...existing, width };
      return createColumn([], width);
    });
    const overflow = row.columns.slice(widths.length).flatMap((column) => column.blocks);
    const last = columns[columns.length - 1];
    if (overflow.length && last) {
      columns[columns.length - 1] = { ...last, blocks: [...last.blocks, ...overflow] };
    }
    return { ...row, columns: distributeEmptyColumns(columns) };
  }
  function distributeEmptyColumns(columns) {
    if (columns.length < 2 || !columns.some((column) => column.blocks.length === 0)) return columns;
    const blocks = columns.flatMap((column) => column.blocks);
    if (blocks.length < 2) return columns;
    const next = columns.map((column) => ({ ...column, blocks: [] }));
    blocks.forEach((block, index) => {
      const slot = Math.min(next.length - 1, Math.floor(index * next.length / blocks.length));
      next[slot]?.blocks.push(block);
    });
    return next;
  }
  function walkBlocks(rows, visit) {
    for (const row of rows) {
      for (const column of row.columns) {
        for (const block of column.blocks) visit(block, row, column);
      }
    }
  }
  function findBlock(rows, id) {
    let found = null;
    walkBlocks(rows, (block) => {
      if (block.id === id) found = block;
    });
    return found;
  }
  function findRow(rows, id) {
    return rows.find((row) => row.id === id) ?? null;
  }
  function findColumn(rows, id) {
    for (const row of rows) {
      const column = row.columns.find((item2) => item2.id === id);
      if (column) return { row, column };
    }
    return null;
  }
  function locateBlock(rows, id) {
    for (let rowIndex = 0; rowIndex < rows.length; rowIndex += 1) {
      const row = rows[rowIndex];
      if (!row) continue;
      for (let columnIndex = 0; columnIndex < row.columns.length; columnIndex += 1) {
        const column = row.columns[columnIndex];
        if (!column) continue;
        const blockIndex = column.blocks.findIndex((block) => block.id === id);
        if (blockIndex >= 0) return { rowIndex, columnIndex, blockIndex };
      }
    }
    return null;
  }
  function firstBlockId(rows) {
    for (const row of rows) {
      for (const column of row.columns) {
        const block = column.blocks[0];
        if (block) return block.id;
      }
    }
    return null;
  }

  // src/model/social.ts
  var SOCIAL_NETWORKS = [
    { id: "linkedin", label: "LinkedIn", token: "linkedin_url" },
    { id: "x", label: "X", token: "x_url" },
    { id: "github", label: "GitHub", token: "github_url" },
    { id: "facebook", label: "Facebook", token: "facebook_url" },
    { id: "instagram", label: "Instagram", token: "instagram_url" },
    { id: "youtube", label: "YouTube", token: "youtube_url" },
    { id: "tiktok", label: "TikTok", token: "tiktok_url" },
    { id: "threads", label: "Threads", token: "threads_url" },
    { id: "bluesky", label: "Bluesky", token: "bluesky_url" },
    { id: "mastodon", label: "Mastodon", token: "mastodon_url" },
    { id: "website", label: "Website", token: "website_url" }
  ];
  var URL_TOKENS = ["linkedin_url", "x_url", "website_url", "cta_url"];
  var NETWORK_IDS = new Set(SOCIAL_NETWORKS.map((item2) => item2.id));
  var TOKEN_IDS = new Set(URL_TOKENS);
  function isSocialNetwork(value) {
    return typeof value === "string" && NETWORK_IDS.has(value);
  }
  function isSocialIconStyle(value) {
    return value === "brand" || value === "mono" || value === "badge-circle" || value === "badge-square";
  }
  function isUrlToken(value) {
    return TOKEN_IDS.has(value);
  }
  function isHttpsUrl(value) {
    const trimmed = value.trim();
    if (!trimmed) return false;
    try {
      const url = new URL(trimmed);
      return url.protocol === "https:" && !url.username && !url.password;
    } catch {
      return false;
    }
  }
  function networkInfo(network) {
    const found = SOCIAL_NETWORKS.find((item2) => item2.id === network);
    if (!found) throw new Error(`Unknown social network: ${network}`);
    return found;
  }
  function defaultSocialLink(network) {
    const token = networkInfo(network).token;
    return TOKEN_IDS.has(token) ? { kind: "token", token } : { kind: "url", url: "" };
  }
  function createSocialItem(network, link = defaultSocialLink(network)) {
    return { id: newId("soc"), network, link };
  }
  function defaultSocialItems() {
    return [createSocialItem("linkedin"), createSocialItem("website")];
  }
  function parseSocialLink(value, network) {
    if (typeof value !== "object" || value === null || Array.isArray(value)) return defaultSocialLink(network);
    const raw = value;
    if (raw.kind === "url" && typeof raw.url === "string") {
      const url = raw.url.trim();
      if (!url) return { kind: "url", url: "" };
      if (isHttpsUrl(url)) return { kind: "url", url };
    }
    if (raw.kind === "token" && typeof raw.token === "string" && isUrlToken(raw.token)) {
      return { kind: "token", token: raw.token };
    }
    return defaultSocialLink(network);
  }
  function parseSocialItems(value) {
    if (!Array.isArray(value)) return defaultSocialItems();
    const items = [];
    for (const entry of value.slice(0, 12)) {
      if (typeof entry === "string" && isSocialNetwork(entry)) {
        items.push(createSocialItem(entry));
        continue;
      }
      if (typeof entry !== "object" || entry === null || Array.isArray(entry)) continue;
      const raw = entry;
      if (!isSocialNetwork(raw.network)) continue;
      items.push({
        id: typeof raw.id === "string" && raw.id ? raw.id : newId("soc"),
        network: raw.network,
        link: parseSocialLink(raw.link, raw.network)
      });
    }
    return items;
  }
  function parseSocialIconStyle(value) {
    if (isSocialIconStyle(value)) return value;
    if (value === "solid") return "badge-square";
    if (value === "outline" || value === "text") return "mono";
    return "brand";
  }
  function addSocialItem(items, network) {
    if (items.length >= 12) return items;
    return [...items, createSocialItem(network)];
  }
  function removeSocialItem(items, id) {
    return items.filter((item2) => item2.id !== id);
  }
  function moveSocialItem(items, id, delta) {
    const index = items.findIndex((item3) => item3.id === id);
    const next = index + delta;
    if (index < 0 || next < 0 || next >= items.length) return items;
    const copy = items.slice();
    const [item2] = copy.splice(index, 1);
    if (!item2) return items;
    copy.splice(next, 0, item2);
    return copy;
  }
  function patchSocialItem(items, id, patch) {
    return items.map((item2) => item2.id === id ? { ...item2, ...patch, id: item2.id } : item2);
  }

  // src/model/ops.ts
  function createBlock(type) {
    const id = newId();
    const base = {
      id,
      style: defaultStyle(),
      spacing: defaultSpacing(),
      visibility: defaultVisibility()
    };
    switch (type) {
      case "logo":
        return { ...base, type, width: 52, href: "{{website_url}}", source: "brand", src: "", radius: 0, alt: "" };
      case "photo":
        return { ...base, type, size: 72, source: "person", src: "", radius: 0, alt: "", href: "" };
      case "text":
        return { ...base, type, style: defaultStyle({ bold: true, fontSize: 15 }), content: "{{display_name}}" };
      case "contact":
        return {
          ...base,
          type,
          style: defaultStyle({ color: "muted", fontSize: 12 }),
          fields: ["email", "phone", "mobile"],
          separator: " \xB7 ",
          layout: "inline",
          icons: false,
          labelStyle: "none"
        };
      case "social":
        return { ...base, type, networks: defaultSocialItems(), iconStyle: "brand", size: 26, color: "ink", iconGap: 6 };
      case "banner":
        return {
          ...base,
          type,
          mode: "button",
          label: "Book a briefing",
          href: "{{website_url}}",
          imageUrl: "",
          background: "primary",
          color: "ink",
          padX: 12,
          padY: 8
        };
      case "legal":
        return { ...base, type, style: defaultStyle({ color: "muted", fontSize: 11 }), content: "{{brand_name}} \xB7 confidential" };
      case "divider":
        return { ...base, type, lineStyle: "solid", thickness: 2, widthPercent: 100 };
      case "spacer":
        return { ...base, type, height: 12 };
      default: {
        const exhaustive = type;
        throw new Error(`Unhandled block type: ${String(exhaustive)}`);
      }
    }
  }
  function mapBlocks(rows, fn) {
    return rows.map((row) => ({
      ...row,
      columns: row.columns.map((column) => ({
        ...column,
        blocks: column.blocks.flatMap((block) => {
          const next = fn(block);
          return next ? [next] : [];
        })
      }))
    }));
  }
  function updateBlock(rows, id, patch) {
    return mapBlocks(rows, (block) => {
      if (block.id !== id) return block;
      return { ...block, ...patch, id: block.id, type: block.type };
    });
  }
  function updateRow(rows, id, patch) {
    return rows.map((row) => row.id === id ? { ...row, ...patch, id: row.id, columns: patch.columns ?? row.columns } : row);
  }
  function updateColumn(rows, id, patch) {
    return rows.map((row) => ({
      ...row,
      columns: row.columns.map((column) => column.id === id ? { ...column, ...patch, id: column.id, blocks: patch.blocks ?? column.blocks } : column)
    }));
  }
  function reidentifyBlock(block) {
    return { ...block, id: newId() };
  }
  function reidentifyRow(row) {
    return {
      ...row,
      id: newId("row"),
      columns: row.columns.map((column) => ({
        ...column,
        id: newId("col"),
        blocks: column.blocks.map(reidentifyBlock)
      }))
    };
  }
  function removeBlockFromRows(rows, id) {
    let taken = null;
    const next = rows.map((row) => ({
      ...row,
      columns: row.columns.map((column) => ({
        ...column,
        blocks: column.blocks.filter((block) => {
          if (block.id !== id) return true;
          taken = block;
          return false;
        })
      }))
    }));
    return { rows: pruneEmpty(next), block: taken };
  }
  function pruneEmpty(rows) {
    return rows.filter((row) => row.columns.some((column) => column.blocks.length > 0));
  }
  function removeBlock(rows, id) {
    return removeBlockFromRows(rows, id).rows;
  }
  function insertBlock(rows, block, target) {
    switch (target.kind) {
      case "row": {
        const next = [...rows];
        next.splice(Math.max(0, Math.min(target.index, next.length)), 0, rowFromBlocks([block]));
        return next;
      }
      case "stack": {
        return rows.map((row) => ({
          ...row,
          columns: row.columns.map((column) => {
            if (column.id !== target.columnId) return column;
            const blocks = [...column.blocks];
            blocks.splice(Math.max(0, Math.min(target.index, blocks.length)), 0, block);
            return { ...column, blocks };
          })
        }));
      }
      case "beside": {
        const at = locateBlock(rows, target.blockId);
        if (!at) return insertBlock(rows, block, { kind: "row", index: rows.length });
        return rows.map((row, rowIndex) => {
          if (rowIndex !== at.rowIndex) return row;
          if (row.columns.length >= 4) {
            const column2 = row.columns[at.columnIndex];
            if (!column2) return row;
            const blocks = [...column2.blocks];
            blocks.splice(target.side === "left" ? at.blockIndex : at.blockIndex + 1, 0, block);
            return {
              ...row,
              columns: row.columns.map((item2, index) => index === at.columnIndex ? { ...item2, blocks } : item2)
            };
          }
          const column = row.columns[at.columnIndex];
          if (!column) return row;
          const moving = column.blocks[at.blockIndex];
          if (!moving) return row;
          const before = column.blocks.slice(0, at.blockIndex);
          const after = column.blocks.slice(at.blockIndex + 1);
          const leftBlocks = target.side === "left" ? [block] : [moving];
          const rightBlocks = target.side === "left" ? [moving] : [block];
          const replacement = [];
          if (before.length) replacement.push({ ...column, id: newId("col"), blocks: before });
          replacement.push(createColumn(leftBlocks, 50), createColumn(rightBlocks, 50));
          if (after.length) replacement.push({ ...column, id: newId("col"), blocks: after });
          const merged = [...row.columns.slice(0, at.columnIndex), ...replacement, ...row.columns.slice(at.columnIndex + 1)];
          if (merged.length > 4) {
            const blocks = [...column.blocks];
            blocks.splice(target.side === "left" ? at.blockIndex : at.blockIndex + 1, 0, block);
            return {
              ...row,
              columns: row.columns.map((item2, index) => index === at.columnIndex ? { ...item2, blocks } : item2)
            };
          }
          const widths = normalizeWidths(merged.map(() => 100 / merged.length));
          return { ...row, columns: merged.map((item2, index) => ({ ...item2, width: widths[index] ?? item2.width })) };
        });
      }
      default: {
        const exhaustive = target;
        return exhaustive;
      }
    }
  }
  function placeBlock(rows, block, target) {
    if (target.kind === "beside" && target.blockId === block.id) return rows;
    const at = locateBlock(rows, block.id);
    let nextTarget = target;
    if (at && target.kind === "stack") {
      const column = rows[at.rowIndex]?.columns[at.columnIndex];
      if (column?.id === target.columnId && at.blockIndex < target.index) {
        nextTarget = { ...target, index: target.index - 1 };
      }
    }
    const without = at ? removeBlockFromRows(rows, block.id).rows : rows;
    return insertBlock(without, block, nextTarget);
  }
  function moveBlock(rows, id, target) {
    const found = findBlock(rows, id);
    if (!found) return rows;
    return placeBlock(rows, found, target);
  }
  function duplicateBlock(rows, id) {
    const at = locateBlock(rows, id);
    const source = findBlock(rows, id);
    if (!at || !source) return rows;
    const column = rows[at.rowIndex]?.columns[at.columnIndex];
    if (!column) return rows;
    return insertBlock(rows, reidentifyBlock(source), { kind: "stack", columnId: column.id, index: at.blockIndex + 1 });
  }
  function moveBlockBy(rows, id, delta) {
    const at = locateBlock(rows, id);
    if (!at) return rows;
    const column = rows[at.rowIndex]?.columns[at.columnIndex];
    if (!column) return rows;
    const nextIndex = at.blockIndex + delta;
    if (nextIndex < 0 || nextIndex >= column.blocks.length) return rows;
    const blocks = [...column.blocks];
    const [item2] = blocks.splice(at.blockIndex, 1);
    if (!item2) return rows;
    blocks.splice(nextIndex, 0, item2);
    return updateColumn(rows, column.id, { blocks });
  }
  function shiftBlockColumn(rows, id, delta) {
    const at = locateBlock(rows, id);
    if (!at) return rows;
    const row = rows[at.rowIndex];
    const source = row?.columns[at.columnIndex];
    const block = source?.blocks[at.blockIndex];
    if (!row || !source || !block) return rows;
    const destIndex = at.columnIndex + delta;
    if (destIndex < 0 || destIndex >= row.columns.length) {
      if (row.columns.length >= 4) return rows;
      const created = createColumn([block], 50);
      const columns = delta < 0 ? [created, ...row.columns] : [...row.columns, created];
      const stripped = columns.map(
        (column) => column.id === source.id ? { ...column, blocks: column.blocks.filter((item2) => item2.id !== id) } : column
      );
      return rows.map((item2, index) => index === at.rowIndex ? pruneEmptyColumns(normalizeRow({ ...item2, columns: stripped })) : item2);
    }
    const dest = row.columns[destIndex];
    if (!dest) return rows;
    return rows.map((item2, index) => {
      if (index !== at.rowIndex) return item2;
      return {
        ...item2,
        columns: item2.columns.map((column) => {
          if (column.id === source.id) return { ...column, blocks: column.blocks.filter((entry) => entry.id !== id) };
          if (column.id === dest.id) return { ...column, blocks: [...column.blocks, block] };
          return column;
        })
      };
    }).map((item2) => pruneEmptyColumns(normalizeRow(item2))).filter((item2) => item2.columns.some((column) => column.blocks.length > 0));
  }
  function pruneEmptyColumns(row) {
    const kept = row.columns.filter((column) => column.blocks.length > 0);
    if (!kept.length || kept.length === row.columns.length) return row;
    return normalizeRow({ ...row, columns: kept });
  }
  function normalizeRow(row) {
    const widths = normalizeWidths(row.columns.map((column) => column.width));
    return { ...row, columns: row.columns.map((column, index) => ({ ...column, width: widths[index] ?? column.width })) };
  }
  function setRowPreset(rows, rowId, preset) {
    return rows.map((row) => row.id === rowId ? applyWidthPreset(row, preset) : row);
  }
  function setColumnWidths(rows, rowId, widths) {
    return rows.map((row) => {
      if (row.id !== rowId) return row;
      const next = normalizeWidths(widths);
      return { ...row, columns: row.columns.map((column, index) => ({ ...column, width: next[index] ?? column.width })) };
    });
  }
  function moveRow(rows, id, toIndex) {
    const from = rows.findIndex((row) => row.id === id);
    if (from < 0) return rows;
    const next = [...rows];
    const [item2] = next.splice(from, 1);
    if (!item2) return rows;
    next.splice(Math.max(0, Math.min(toIndex, next.length)), 0, item2);
    return next;
  }
  function duplicateRow(rows, id) {
    const index = rows.findIndex((row) => row.id === id);
    const source = rows[index];
    if (!source) return rows;
    const next = [...rows];
    next.splice(index + 1, 0, reidentifyRow(source));
    return next;
  }
  function removeRow(rows, id) {
    return rows.filter((row) => row.id !== id);
  }
  function addColumn(rows, rowId) {
    return rows.map((row) => {
      if (row.id !== rowId || row.columns.length >= 4) return row;
      const columns = [...row.columns, createColumn([], 20)];
      const widths = normalizeWidths(columns.map(() => 100 / columns.length));
      return { ...row, columns: columns.map((column, index) => ({ ...column, width: widths[index] ?? column.width })) };
    });
  }
  function activeTree(doc2, variant) {
    return variant === "reply" ? doc2.reply : doc2.newMessage;
  }
  function withTree(doc2, variant, tree) {
    return {
      ...doc2,
      updatedAt: (/* @__PURE__ */ new Date()).toISOString(),
      newMessage: variant === "newMessage" ? tree : doc2.newMessage,
      reply: variant === "reply" ? tree : doc2.reply
    };
  }
  function appendBlock(rows, block) {
    if (!rows.length) return [rowFromBlocks([block])];
    const last = rows[rows.length - 1];
    const column = last?.columns[last.columns.length - 1];
    if (!last || !column) return [...rows, rowFromBlocks([block])];
    return insertBlock(rows, block, { kind: "stack", columnId: column.id, index: column.blocks.length });
  }

  // src/model/presets.ts
  function named(block, patch) {
    return { ...block, ...patch, id: block.id, type: block.type };
  }
  var LAYOUT_PRESETS = [
    {
      id: "blank",
      name: "Blank",
      blurb: "One empty row.",
      rows: () => [createRow([createColumn([], 100)])]
    },
    {
      id: "photo-left",
      name: "Photo left",
      blurb: "Portrait beside name, title, and contact.",
      rows: () => {
        const photo2 = createBlock("photo");
        const name = named(createBlock("text"), { content: "{{display_name}}", style: defaultStyle({ bold: true, fontSize: 18, color: "primary" }) });
        const title = named(createBlock("text"), { content: "{{job_title}} \xB7 {{department}}", style: defaultStyle({ color: "muted", fontSize: 13 }) });
        const contact2 = createBlock("contact");
        return [createRow([createColumn([photo2], 34), createColumn([name, title, contact2], 66)])];
      }
    },
    {
      id: "logo-top",
      name: "Logo top",
      blurb: "Logo above a stacked identity block.",
      rows: () => [rowFromBlocks([createBlock("logo")]), rowFromBlocks([createBlock("text"), createBlock("contact")])]
    },
    {
      id: "two-column-contact",
      name: "Two-column contact",
      blurb: "Identity on the left, contact details on the right.",
      rows: () => {
        const name = named(createBlock("text"), { content: "{{display_name}}", style: defaultStyle({ bold: true, fontSize: 16 }) });
        const title = named(createBlock("text"), { content: "{{job_title}}", style: defaultStyle({ color: "muted" }) });
        return [createRow([createColumn([name, title], 50), createColumn([createBlock("contact")], 50)])];
      }
    },
    {
      id: "banner-bottom",
      name: "Banner bottom",
      blurb: "Identity stack with a call to action underneath.",
      rows: () => [
        rowFromBlocks([createBlock("logo"), createBlock("text"), createBlock("contact"), createBlock("social")]),
        rowFromBlocks([createBlock("banner")])
      ]
    },
    {
      id: "logo-rail",
      name: "Logo rail",
      blurb: "Logo column beside the full identity stack.",
      rows: () => [
        createRow([
          createColumn([createBlock("logo")], 28),
          createColumn([createBlock("text"), createBlock("contact"), createBlock("social")], 72)
        ])
      ]
    }
  ];

  // src/model/darkMode.ts
  var DARK_TEXT = "#E8EEF2";
  var DARK_MUTED = "#C5D0D2";
  var DARK_ICON = "#E8EEF2";
  var LIGHTEN_FLOOR = 170;
  var HEX = /^#[0-9A-Fa-f]{6}$/;
  function defaultDarkModeColors() {
    return { text: "", muted: "", link: "", icon: "" };
  }
  function safeHex(value) {
    if (typeof value !== "string") return "";
    const raw = value.trim();
    return HEX.test(raw) ? raw : "";
  }
  function parseRgb(hex) {
    const raw = hex.slice(1);
    return [Number.parseInt(raw.slice(0, 2), 16), Number.parseInt(raw.slice(2, 4), 16), Number.parseInt(raw.slice(4, 6), 16)];
  }
  function luma(r, g, b) {
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  function toHex(r, g, b) {
    return `#${r.toString(16).padStart(2, "0")}${g.toString(16).padStart(2, "0")}${b.toString(16).padStart(2, "0")}`.toUpperCase();
  }
  function lightenForDark(hexColor, floor = LIGHTEN_FLOOR) {
    const valid = safeHex(hexColor) || "#0B3D2E";
    const [r, g, b] = parseRgb(valid);
    const value = luma(r, g, b);
    if (value >= floor) return toHex(r, g, b);
    const t = Math.min(1, Math.max(0.35, (floor - value) / Math.max(floor, 1)));
    return toHex(Math.round(r + (255 - r) * t), Math.round(g + (255 - g) * t), Math.round(b + (255 - b) * t));
  }
  function resolveDarkModeColors(darkMode, brand) {
    const raw = darkMode ?? defaultDarkModeColors();
    const primary = safeHex(brand.primary) || "#0B3D2E";
    return {
      text: safeHex(raw.text) || DARK_TEXT,
      muted: safeHex(raw.muted) || DARK_MUTED,
      link: safeHex(raw.link) || lightenForDark(primary),
      icon: safeHex(raw.icon) || DARK_ICON
    };
  }

  // src/model/types.ts
  var SCHEMA_VERSION = 2;
  var LEGACY_SCHEMA_VERSION = 1;

  // src/model/starters.ts
  function text(id, content, style = {}) {
    const block = createBlock("text");
    if (block.type !== "text") return block;
    return { ...block, id, content, style: defaultStyle(style) };
  }
  function contact(id, fields, layout = "stack") {
    const block = createBlock("contact");
    if (block.type !== "contact") return block;
    return { ...block, id, fields, layout, style: defaultStyle({ fontSize: 12, color: "muted" }) };
  }
  function logo(id) {
    const block = createBlock("logo");
    if (block.type !== "logo") return block;
    return { ...block, id, width: 52 };
  }
  function photo(id, size) {
    const block = createBlock("photo");
    if (block.type !== "photo") return block;
    return { ...block, id, size };
  }
  function divider(id, color = "primary") {
    const block = createBlock("divider");
    if (block.type !== "divider") return block;
    return { ...block, id, style: defaultStyle({ color, paddingY: 6 }) };
  }
  function social(id, networks) {
    const block = createBlock("social");
    if (block.type !== "social") return block;
    return { ...block, id, networks: networks.map((network) => createSocialItem(network)) };
  }
  function banner(id) {
    const block = createBlock("banner");
    if (block.type !== "banner") return block;
    return { ...block, id, label: "See this quarter's briefing", href: "{{website_url}}" };
  }
  function legal(id, content) {
    const block = createBlock("legal");
    if (block.type !== "legal") return block;
    return { ...block, id, content, style: defaultStyle({ color: "muted", fontSize: 11 }) };
  }
  function spacer(id) {
    const block = createBlock("spacer");
    if (block.type !== "spacer") return block;
    return { ...block, id, height: 8 };
  }
  function stack(blocks) {
    const row = rowFromBlocks(blocks);
    return { ...row, id: newId("row") };
  }
  function split(left, right, widths = [40, 60]) {
    return createRow([createColumn(left, widths[0]), createColumn(right, widths[1])]);
  }
  function doc(id, name, newMessage, reply) {
    return {
      schemaVersion: SCHEMA_VERSION,
      id,
      name,
      brandKitId: "brightharbor",
      darkMode: defaultDarkModeColors(),
      newMessage,
      reply,
      updatedAt: "2026-12-29T00:00:00.000Z"
    };
  }
  var replyCompact = [
    stack([
      text("r_name", "{{display_name}}", { bold: true, fontSize: 13, paddingY: 1 }),
      text("r_title", "{{job_title}} \xB7 {{company}}", { color: "muted", fontSize: 12, paddingY: 1 }),
      contact("r_contact", ["email", "phone"], "inline")
    ])
  ];
  var STARTERS = [
    {
      id: "blank",
      name: "Blank",
      blurb: "One empty row. Add blocks when you are ready.",
      document: doc("starter-blank", "Blank", [createRow([createColumn([], 100)])], [createRow([createColumn([], 100)])])
    },
    {
      id: "classic",
      name: "Classic details",
      blurb: "Logo, photo beside identity, social icons, and a banner.",
      document: doc("starter-classic", "Classic details", [
        stack([logo("c_logo")]),
        split(
          [photo("c_photo", 72)],
          [
            text("c_name", "{{display_name}}", { bold: true, fontSize: 18, color: "primary", paddingY: 0 }),
            text("c_title", "{{job_title}} \xB7 {{department}}", { color: "muted", fontSize: 13, paddingY: 2 }),
            contact("c_contact", ["email", "phone", "mobile"])
          ]
        ),
        stack([divider("c_div"), social("c_social", ["linkedin", "x", "website"]), banner("c_banner")])
      ], replyCompact)
    },
    {
      id: "rail",
      name: "Photo and brand rail",
      blurb: "Photo on the left, identity and contact on the right.",
      document: doc("starter-rail", "Photo and brand rail", [
        split(
          [photo("rail_photo", 76)],
          [
            text("rail_name", "{{display_name}}", { bold: true, fontSize: 17, color: "primary" }),
            text("rail_title", "{{job_title}} \xB7 {{office}}", { color: "muted", fontSize: 12 }),
            contact("rail_contact", ["email", "phone", "website_url"])
          ]
        ),
        stack([divider("rail_div", "accent"), logo("rail_logo")])
      ], replyCompact)
    },
    {
      id: "compact",
      name: "Compact reply",
      blurb: "A short identity line for replies and forwards.",
      document: doc("starter-compact", "Compact reply", replyCompact, replyCompact)
    },
    {
      id: "minimal",
      name: "Minimal text",
      blurb: "No images. Readable when a client blocks pictures.",
      document: doc("starter-minimal", "Minimal text", [
        stack([
          text("m_name", "{{display_name}}", { bold: true, fontSize: 16, paddingY: 1 }),
          text("m_title", "{{job_title}} \xB7 {{department}}", { color: "muted", fontSize: 13, paddingY: 1 }),
          divider("m_div", "muted"),
          contact("m_contact", ["email", "phone", "website_url"])
        ])
      ], replyCompact)
    },
    {
      id: "promo",
      name: "Social and banner",
      blurb: "Identity, social links, and one call to action.",
      document: doc("starter-promo", "Social and banner", [
        stack([
          logo("p_logo"),
          text("p_name", "{{display_name}}", { bold: true, fontSize: 16, color: "primary", paddingY: 4 }),
          text("p_title", "{{job_title}} \xB7 {{company}}", { color: "muted", fontSize: 12, paddingY: 1 }),
          contact("p_contact", ["email", "phone"], "inline"),
          social("p_social", ["linkedin", "website"]),
          spacer("p_space"),
          banner("p_banner")
        ])
      ], replyCompact)
    },
    {
      id: "legal",
      name: "Legal notice",
      blurb: "Short identity block above a confidentiality notice.",
      document: doc("starter-legal", "Legal notice", [
        stack([
          text("l_name", "{{display_name}}", { bold: true, fontSize: 15, color: "primary", paddingY: 1 }),
          text("l_title", "{{job_title}} \xB7 {{company}}", { color: "muted", fontSize: 12, paddingY: 1 }),
          contact("l_contact", ["email", "phone"], "inline"),
          divider("l_div"),
          legal("l_legal", "{{brand_name}}: This message is confidential and intended only for the named recipient.")
        ])
      ], replyCompact)
    },
    {
      id: "executive",
      name: "Executive offices",
      blurb: "Title, office, and several contact lines.",
      document: doc("starter-exec", "Executive offices", [
        stack([
          logo("e_logo"),
          text("e_name", "{{display_name}}", { bold: true, fontSize: 18, color: "primary", paddingY: 6 }),
          text("e_title", "{{job_title}}", { fontSize: 13, paddingY: 1 }),
          text("e_office", "{{office}} \xB7 {{company}}", { color: "muted", fontSize: 12, paddingY: 1 }),
          divider("e_div", "accent"),
          contact("e_contact", ["phone", "mobile", "email", "website_url"]),
          social("e_social", ["linkedin"])
        ])
      ], replyCompact)
    }
  ];
  function starterById(id) {
    const found = STARTERS.find((item2) => item2.id === id) ?? STARTERS.find((item2) => item2.id === "classic") ?? STARTERS[0];
    if (!found) throw new Error("No starters defined");
    return JSON.parse(JSON.stringify(found.document));
  }
  function blankDocument(name = "Untitled signature") {
    const blank = STARTERS.find((item2) => item2.id === "blank");
    if (!blank) throw new Error("Blank starter is missing");
    const document2 = JSON.parse(JSON.stringify(blank.document));
    return { ...document2, id: `sig_${Date.now().toString(36)}`, name };
  }

  // src/model/tokens.ts
  var FIELD_TOKENS = [
    { key: "display_name", label: "Display name", group: "employee" },
    { key: "first_name", label: "First name", group: "employee" },
    { key: "last_name", label: "Last name", group: "employee" },
    { key: "job_title", label: "Job title", group: "employee" },
    { key: "email", label: "Email", group: "employee" },
    { key: "phone", label: "Phone", group: "employee" },
    { key: "mobile", label: "Mobile", group: "employee" },
    { key: "department", label: "Department", group: "employee" },
    { key: "office", label: "Office", group: "employee" },
    { key: "company", label: "Company", group: "employee" },
    { key: "photo_url", label: "Photo", group: "employee" },
    { key: "website_url", label: "Website", group: "employee" },
    { key: "linkedin_url", label: "LinkedIn", group: "social" },
    { key: "x_url", label: "X", group: "social" },
    { key: "github_url", label: "GitHub", group: "social" },
    { key: "facebook_url", label: "Facebook", group: "social" },
    { key: "instagram_url", label: "Instagram", group: "social" },
    { key: "youtube_url", label: "YouTube", group: "social" },
    { key: "tiktok_url", label: "TikTok", group: "social" },
    { key: "threads_url", label: "Threads", group: "social" },
    { key: "bluesky_url", label: "Bluesky", group: "social" },
    { key: "mastodon_url", label: "Mastodon", group: "social" },
    { key: "brand_name", label: "Brand name", group: "brand" },
    { key: "cta_label", label: "Call to action", group: "brand" },
    { key: "cta_url", label: "Call to action URL", group: "brand" }
  ];
  var TOKEN_RE = /\{\{\s*([a-z0-9_]+)\s*\}\}/gi;
  function fieldCatalog() {
    return FIELD_TOKENS.map((token) => ({ ...token }));
  }
  function knownTokenKeys() {
    return new Set(FIELD_TOKENS.map((token) => token.key));
  }
  function listTokens(text2) {
    const keys = [];
    for (const match of text2.matchAll(TOKEN_RE)) {
      const key = match[1];
      if (key) keys.push(key);
    }
    return keys;
  }
  function unknownTokens(text2) {
    const known = knownTokenKeys();
    return [...new Set(listTokens(text2).filter((key) => !known.has(key)))];
  }
  function resolveToken(key, person, brand) {
    if (key === "brand_name") return brand.company;
    if (key === "cta_label") return brand.ctaLabel ?? "";
    if (key === "cta_url") return brand.ctaUrl ?? "";
    if (key === "website_url") return person.website_url || brand.websiteUrl;
    if (key in person) {
      const value = person[key];
      return typeof value === "string" ? value : "";
    }
    return "";
  }
  function mergeText(text2, person, brand) {
    return text2.replace(TOKEN_RE, (_full, key) => resolveToken(key, person, brand));
  }
  var SAMPLE_PERSON = {
    id: "nia-voss",
    display_name: "Nia Voss",
    first_name: "Nia",
    last_name: "Voss",
    job_title: "VP Engineering",
    email: "nia.voss@brightharbor.example",
    phone: "+1 555 0100",
    mobile: "+1 555 0101",
    department: "Engineering",
    office: "Millbrook",
    company: "Bright Harbor Co",
    photo_url: "",
    linkedin_url: "https://www.linkedin.com/in/example",
    x_url: "https://x.com/example",
    github_url: "",
    facebook_url: "",
    instagram_url: "https://www.instagram.com/example",
    youtube_url: "",
    tiktok_url: "",
    threads_url: "",
    bluesky_url: "",
    mastodon_url: "",
    website_url: "https://brightharbor.example"
  };
  var SAMPLE_BRAND = {
    id: "brightharbor",
    name: "Bright Harbor",
    company: "Bright Harbor Co",
    primary: "#0B3D2E",
    accent: "#C45C26",
    ink: "#121715",
    muted: "#5C6662",
    fontStack: "Arial, Helvetica, sans-serif",
    logoUrl: "./assets/logo.svg",
    bannerUrl: "",
    websiteUrl: "https://brightharbor.example",
    disclaimer: "This message is intended only for the named recipient.",
    logoDarkOnTransparent: true
  };

  // src/signops.ts
  var TABLE_WIDTH = 480;
  var CONTACT_FIELDS = ["email", "phone", "mobile", "website_url", "office", "company", "department", "job_title"];
  var SHORT = { email: "E", phone: "T", mobile: "M", website_url: "W", office: "Office", company: "Company", department: "Dept", job_title: "Title" };
  var FULL = { email: "Email", phone: "Phone", mobile: "Mobile", website_url: "Web", office: "Office", company: "Company", department: "Department", job_title: "Title" };
  function contactLabel(field4, style) {
    const label = style === "short" ? SHORT[field4] : style === "full" ? FULL[field4] : "";
    return label ? `${label}: ` : "";
  }
  function externalOnly(raw) {
    return raw.external_only === true ? { external_only: true } : {};
  }
  function joinedText(content, person, brand) {
    const parts = content.trim().split(/(\s*[·•|/,–—-]\s*)/);
    const fields = parts.filter((_, i) => i % 2 === 0);
    if (fields.length < 2 || !fields.every((f) => /^\{\{\s*[a-z_][a-z0-9_]*\s*\}\}$/.test(f.trim()))) {
      return mergeText(content, person, brand).trim();
    }
    let out = "";
    fields.forEach((field4, i) => {
      const value = mergeText(field4, person, brand).trim();
      if (value) out += (out ? parts[2 * i - 1] : "") + value;
    });
    return out;
  }
  function hasBlocks(rows) {
    return rows.some((row) => row.columns.some((column) => column.blocks.length > 0));
  }
  function newBlock(type, host) {
    const block = createBlock(type);
    if (block.type === "legal") return { ...block, content: "" };
    if (block.type === "logo") return { ...block, width: 120 };
    if (block.type === "banner" && host.useTemplateCta) return { ...block, label: "{{cta_label}}", href: "{{cta_url}}" };
    return block;
  }
  function hostRows(rows, host) {
    if (!hasBlocks(rows)) return rows;
    let legal2 = false;
    const out = rows.map((row) => ({
      ...row,
      id: newId("row"),
      columns: row.columns.map((column) => ({
        ...column,
        id: newId("col"),
        blocks: column.blocks.map((block) => {
          const id = newId();
          if (block.type === "legal") {
            legal2 = true;
            return { ...block, id, content: "" };
          }
          if (block.type === "logo") return { ...block, id, width: Math.max(block.width, 120) };
          if (block.type === "banner" && host.useTemplateCta) return { ...block, id, label: "{{cta_label}}", href: "{{cta_url}}" };
          return { ...block, id };
        })
      }))
    }));
    if (!legal2) {
      const block = newBlock("legal", host);
      out.push(rowFromBlocks([{ ...block, style: defaultStyle({ color: "muted", fontSize: 11 }) }]));
    }
    return out;
  }
  function hostStarter(doc2, host) {
    const next = cloneDocument(doc2);
    return { ...next, name: host.name ?? next.name, newMessage: hostRows(next.newMessage, host), reply: hostRows(next.reply, host) };
  }
  function galleryDocuments(host = {}) {
    const base = STARTERS[0]?.document;
    if (!base) return [];
    const presets = LAYOUT_PRESETS.filter((p) => p.id !== "blank").map((p) => hostStarter({ ...base, name: p.name, newMessage: p.rows() }, host));
    return [...presets, ...STARTERS.filter((s) => s.id !== "blank").map((s) => hostStarter(s.document, host))];
  }
  function keyScope(wrap) {
    let inside = false;
    const track = (event) => {
      if (event.target instanceof Node && event.target !== document.body) inside = wrap.contains(event.target);
    };
    document.addEventListener("pointerdown", track, true);
    document.addEventListener("focusin", track, true);
    return {
      owns(event) {
        if (!wrap.isConnected || wrap.getClientRects().length === 0 || document.querySelector("dialog[open]")) return false;
        const target = event.target;
        if (target instanceof Node && wrap.contains(target)) return true;
        return inside && (target === document.body || target === document.documentElement);
      },
      stop() {
        document.removeEventListener("pointerdown", track, true);
        document.removeEventListener("focusin", track, true);
      }
    };
  }

  // src/model/migrate.ts
  function isLegacyColumns(block) {
    return block.type === "columns";
  }
  function flattenBlocks(blocks) {
    const flat = [];
    for (const block of blocks) {
      if (isLegacyColumns(block)) {
        flat.push(...flattenBlocks(block.columns[0]), ...flattenBlocks(block.columns[1]));
        continue;
      }
      flat.push(block);
    }
    return flat;
  }
  function migrateLegacyTree(blocks) {
    const rows = [];
    for (const block of blocks) {
      if (!isLegacyColumns(block)) {
        rows.push(rowFromBlocks([block]));
        continue;
      }
      rows.push(createRow([createColumn(flattenBlocks(block.columns[0]), 40), createColumn(flattenBlocks(block.columns[1]), 60)]));
    }
    return rows;
  }

  // src/model/parse.ts
  var DocumentError = class extends Error {
    constructor(message) {
      super(message);
      this.name = "DocumentError";
    }
  };
  function asRecord(value, label) {
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      throw new DocumentError(`${label} must be an object`);
    }
    return value;
  }
  function asString(value, fallback = "") {
    return typeof value === "string" ? value : fallback;
  }
  function parseStyle(value) {
    if (value === void 0) return defaultStyle();
    const raw = asRecord(value, "style");
    const bold = raw.bold === true;
    const fontWeight = clampInt(raw.fontWeight, 400, 700, bold ? 700 : 400);
    return {
      color: isStyleColor(raw.color) ? raw.color : "ink",
      font: isBrandFont(raw.font) ? raw.font : "brand",
      fontSize: clampInt(raw.fontSize, 10, 28, 13),
      fontWeight,
      lineHeight: clampNumber(raw.lineHeight, 1, 2, 1.4),
      letterSpacing: clampNumber(raw.letterSpacing, -1, 4, 0),
      align: isAlign(raw.align) ? raw.align : "left",
      bold: fontWeight >= 600,
      paddingY: clampInt(raw.paddingY, 0, 24, 2),
      link: asString(raw.link)
    };
  }
  function parseSpacing(value, fallbackPadding = 0) {
    if (value === void 0) return defaultSpacing({ padding: fallbackPadding });
    const raw = asRecord(value, "spacing");
    return {
      padding: clampInt(raw.padding, 0, 32, fallbackPadding),
      margin: clampInt(raw.margin, 0, 32, 0)
    };
  }
  function parseVisibility(value) {
    if (value === void 0) return defaultVisibility();
    const raw = asRecord(value, "visibility");
    return {
      hideOnReply: raw.hideOnReply === true,
      hideOnMobile: raw.hideOnMobile === true
    };
  }
  function parseFields(value) {
    if (!Array.isArray(value)) return ["email", "phone"];
    return value.filter((item2) => typeof item2 === "string").slice(0, 10);
  }
  function blockBase(raw) {
    const style = parseStyle(raw.style);
    return {
      id: asString(raw.id) || newId(),
      style,
      spacing: parseSpacing(raw.spacing, style.paddingY),
      visibility: parseVisibility(raw.visibility),
      ...externalOnly(raw)
    };
  }
  function parseBlock(value) {
    const raw = asRecord(value, "block");
    const base = blockBase(raw);
    const type = raw.type;
    switch (type) {
      case "logo":
        return {
          ...base,
          type,
          width: clampInt(raw.width, 40, 240, 120),
          href: asString(raw.href),
          source: isImageSource(raw.source) ? raw.source : "brand",
          src: asString(raw.src),
          radius: clampInt(raw.radius, 0, 999, 0),
          alt: asString(raw.alt)
        };
      case "photo":
        return {
          ...base,
          type,
          size: clampInt(raw.size, 32, 128, 64),
          source: isImageSource(raw.source) ? raw.source : "person",
          src: asString(raw.src),
          radius: clampInt(raw.radius, 0, 999, 0),
          alt: asString(raw.alt),
          href: asString(raw.href)
        };
      case "text":
        return { ...base, type, content: asString(raw.content) };
      case "contact":
        return {
          ...base,
          type,
          fields: parseFields(raw.fields),
          separator: asString(raw.separator, " \xB7 ") || " \xB7 ",
          layout: raw.layout === "stack" ? "stack" : "inline",
          icons: raw.icons === true,
          labelStyle: isLabelStyle(raw.labelStyle) ? raw.labelStyle : "none"
        };
      case "social":
        return {
          ...base,
          type,
          networks: parseSocialItems(raw.networks),
          iconStyle: parseSocialIconStyle(raw.iconStyle),
          size: clampInt(raw.size, 16, 36, 26),
          color: isBrandColor(raw.color) ? raw.color : "primary",
          iconGap: clampInt(raw.iconGap, 0, 16, 6)
        };
      case "banner":
        return {
          ...base,
          type,
          mode: raw.mode === "image" ? "image" : "button",
          label: asString(raw.label, "Learn more"),
          href: asString(raw.href),
          imageUrl: asString(raw.imageUrl),
          background: isBrandColor(raw.background) ? raw.background : "primary",
          color: isBrandColor(raw.color) ? raw.color : "ink",
          padX: clampInt(raw.padX, 4, 24, 12),
          padY: clampInt(raw.padY, 2, 20, 8)
        };
      case "legal":
        return { ...base, type, content: "" };
      case "divider":
        return {
          ...base,
          type,
          lineStyle: isLineStyle(raw.lineStyle) ? raw.lineStyle : "solid",
          thickness: clampInt(raw.thickness, 1, 6, 2),
          widthPercent: clampInt(raw.widthPercent, 20, 100, 100)
        };
      case "spacer":
        return { ...base, type, height: clampInt(raw.height, 4, 48, 12) };
      default:
        throw new DocumentError(`Unknown block type: ${String(type)}`);
    }
  }
  function parseLegacyBlock(value) {
    const raw = asRecord(value, "block");
    if (raw.type === "columns") {
      const cols = Array.isArray(raw.columns) ? raw.columns : [];
      const left = Array.isArray(cols[0]) ? cols[0].map(parseLegacyBlock) : [];
      const right = Array.isArray(cols[1]) ? cols[1].map(parseLegacyBlock) : [];
      return { id: asString(raw.id) || newId(), type: "columns", columns: [left, right] };
    }
    return parseBlock(value);
  }
  function parseColumn(value) {
    const raw = asRecord(value, "column");
    const blocks = Array.isArray(raw.blocks) ? raw.blocks.map(parseBlock) : [];
    const column = createColumn(blocks, clampInt(raw.width, 8, 100, 100));
    return {
      ...column,
      id: asString(raw.id) || column.id,
      spacing: parseSpacing(raw.spacing),
      background: safeHexOrEmpty(raw.background),
      borderWidth: clampInt(raw.borderWidth, 0, 4, 0),
      borderColor: safeHexOrEmpty(raw.borderColor),
      valign: isVAlign(raw.valign) ? raw.valign : "top"
    };
  }
  function parseRow(value) {
    const raw = asRecord(value, "row");
    const parsed = Array.isArray(raw.columns) ? raw.columns.map(parseColumn) : [];
    const columns = parsed.slice(0, 4);
    if (parsed.length > 4 && columns[3]) {
      columns[3] = { ...columns[3], blocks: [...columns[3].blocks, ...parsed.slice(4).flatMap((column) => column.blocks)] };
    }
    if (!columns.length) columns.push(createColumn());
    const widths = normalizeWidths(columns.map((column) => column.width));
    const row = createRow(columns.map((column, index) => ({ ...column, width: widths[index] ?? 100 })));
    return {
      ...row,
      id: asString(raw.id) || row.id,
      valign: isVAlign(raw.valign) ? raw.valign : "top",
      gap: clampInt(raw.gap, 0, 32, 12),
      spacing: parseSpacing(raw.spacing),
      background: safeHexOrEmpty(raw.background),
      borderWidth: clampInt(raw.borderWidth, 0, 4, 0),
      borderColor: safeHexOrEmpty(raw.borderColor),
      visibility: parseVisibility(raw.visibility),
      ...externalOnly(raw)
    };
  }
  function parseRows(value, label, legacy) {
    if (!Array.isArray(value)) throw new DocumentError(`${label} must be an array`);
    if (legacy) return migrateLegacyTree(value.map(parseLegacyBlock));
    return value.map(parseRow);
  }
  function parseDarkMode(value) {
    if (value === void 0 || value === null) return defaultDarkModeColors();
    if (typeof value !== "object" || Array.isArray(value)) return defaultDarkModeColors();
    const raw = value;
    return {
      text: safeHex(raw.text),
      muted: safeHex(raw.muted),
      link: safeHex(raw.link),
      icon: safeHex(raw.icon)
    };
  }
  function parseDocument(value) {
    let raw = value;
    if (typeof value === "string") {
      try {
        raw = JSON.parse(value);
      } catch {
        throw new DocumentError("Document JSON is invalid");
      }
    }
    const doc2 = asRecord(raw, "document");
    const version = doc2.schemaVersion;
    if (version !== SCHEMA_VERSION && version !== LEGACY_SCHEMA_VERSION) {
      throw new DocumentError(`Unsupported schemaVersion: ${String(version)}`);
    }
    const legacy = version === LEGACY_SCHEMA_VERSION;
    return {
      schemaVersion: SCHEMA_VERSION,
      id: asString(doc2.id) || newId("sig"),
      name: asString(doc2.name, "Untitled signature"),
      brandKitId: asString(doc2.brandKitId, "brightharbor"),
      darkMode: parseDarkMode(doc2.darkMode),
      newMessage: parseRows(doc2.newMessage, "newMessage", legacy),
      reply: parseRows(doc2.reply, "reply", legacy),
      updatedAt: asString(doc2.updatedAt, (/* @__PURE__ */ new Date()).toISOString())
    };
  }
  function serializeDocument(doc2) {
    return JSON.stringify(doc2);
  }
  function cloneDocument(doc2) {
    return parseDocument(JSON.parse(JSON.stringify(doc2)));
  }

  // src/model/history.ts
  function createHistory(doc2) {
    return { past: [], present: cloneDocument(doc2), future: [] };
  }
  function sampleVersionHistory(doc2) {
    const now = Date.now();
    const day = 24 * 60 * 60 * 1e3;
    const base = cloneDocument(doc2);
    return [
      {
        id: "v_current",
        label: "Current draft",
        author: "Nia Voss",
        status: "current",
        savedAt: new Date(now - 2 * 60 * 1e3).toISOString(),
        document: cloneDocument(base),
        summary: ["Editing in progress"]
      },
      {
        id: "v_pub",
        label: "Published",
        author: "Nia Voss",
        status: "published",
        savedAt: new Date(now - day).toISOString(),
        document: cloneDocument(base),
        summary: ["Published for Bright Harbor Co"]
      },
      {
        id: "v_legal",
        label: "Draft",
        author: "Alex Sample",
        status: "draft",
        savedAt: new Date(now - 9 * day).toISOString(),
        document: cloneDocument(base),
        summary: ["Added legal text block", "Divider above legal text", "Name & title color set to Ink"]
      }
    ];
  }
  function pushHistory(state, next) {
    return {
      past: [...state.past, cloneDocument(state.present)].slice(-50),
      present: cloneDocument(next),
      future: []
    };
  }
  function undo(state) {
    const previous = state.past.at(-1);
    if (!previous) return state;
    return {
      past: state.past.slice(0, -1),
      present: cloneDocument(previous),
      future: [cloneDocument(state.present), ...state.future]
    };
  }
  function redo(state) {
    const next = state.future[0];
    if (!next) return state;
    return {
      past: [...state.past, cloneDocument(state.present)],
      present: cloneDocument(next),
      future: state.future.slice(1)
    };
  }
  function snapshotVersion(doc2, label, extras = {}) {
    const record = {
      id: `v_${Date.now().toString(36)}`,
      label,
      savedAt: (/* @__PURE__ */ new Date()).toISOString(),
      document: cloneDocument(doc2),
      author: extras.author ?? "IT admin",
      status: extras.status ?? "draft"
    };
    if (extras.summary) record.summary = extras.summary;
    return record;
  }

  // src/sanitize/html.ts
  var ALLOWED_TAGS = /* @__PURE__ */ new Set([
    "table",
    "tbody",
    "tr",
    "td",
    "a",
    "img",
    "span",
    "br",
    "strong",
    "em",
    "p"
  ]);
  var ALLOWED_ATTRS = {
    table: /* @__PURE__ */ new Set(["role", "cellpadding", "cellspacing", "border", "width", "style"]),
    tbody: /* @__PURE__ */ new Set([]),
    tr: /* @__PURE__ */ new Set([]),
    td: /* @__PURE__ */ new Set(["width", "height", "align", "valign", "style", "colspan"]),
    a: /* @__PURE__ */ new Set(["href", "style", "target", "rel", "aria-label"]),
    img: /* @__PURE__ */ new Set(["src", "alt", "width", "height", "style", "border"]),
    span: /* @__PURE__ */ new Set(["style"]),
    br: /* @__PURE__ */ new Set([]),
    strong: /* @__PURE__ */ new Set(["style"]),
    em: /* @__PURE__ */ new Set(["style"]),
    p: /* @__PURE__ */ new Set(["style"])
  };
  var SAFE_STYLE = /^(?:(?:color|background(?:-color)?|font(?:-family|-size|-weight|-style)?|text-decoration|text-align|line-height|padding(?:-(?:top|right|bottom|left))?|margin(?:-(?:top|right|bottom|left))?|border(?:-(?:top|right|bottom|left|collapse|spacing|radius|style|width|color))?|width|height|max-width|display|vertical-align|letter-spacing)\s*:\s*[^;]+;?\s*)+$/i;
  function escapeHtml(value) {
    return value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;");
  }
  function decodeText(value) {
    return value.replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&quot;", '"').replaceAll("&#39;", "'").replaceAll("&nbsp;", "\xA0").replaceAll("&amp;", "&");
  }
  var MAILTO = /^mailto:[^\s@]+@[^\s@]+\.[^\s@]+$/i;
  function safeUrl(value) {
    const trimmed = value.trim();
    if (!trimmed) return "";
    try {
      const url = new URL(trimmed);
      if (url.protocol === "https:") return url.toString();
      if (url.protocol === "mailto:" && MAILTO.test(trimmed)) return trimmed;
      return "";
    } catch {
      return "";
    }
  }
  var RELATIVE_IMAGE = /^\/(?:static\/designer\/social\/[a-z/-]+\.png|assets\/[0-9]+\/[A-Za-z0-9_][A-Za-z0-9._-]*)$/;
  function safeImageSrc(value) {
    const trimmed = value.trim();
    if (!trimmed || trimmed.includes("..") || trimmed.startsWith("//")) return "";
    if (RELATIVE_IMAGE.test(trimmed)) return trimmed;
    const absolute = safeUrl(trimmed);
    return absolute.startsWith("https:") ? absolute : "";
  }
  function sanitizeStyle(value) {
    const compact = value.replace(/\s+/g, " ").trim();
    if (!compact) return "";
    if (/expression|javascript|behavior|@import|url\s*\(/i.test(compact)) return "";
    return SAFE_STYLE.test(compact) ? compact : "";
  }
  function sanitizeAttr(tag, name, value) {
    const allowed = ALLOWED_ATTRS[tag];
    if (!allowed || !allowed.has(name)) return null;
    if (name.startsWith("on")) return null;
    if (name === "href") {
      const url = safeUrl(value);
      return url ? url : null;
    }
    if (name === "src") {
      const url = safeImageSrc(value);
      return url ? url : null;
    }
    if (name === "style") {
      const style = sanitizeStyle(value);
      return style ? style : null;
    }
    if (name === "target") return value === "_blank" ? "_blank" : null;
    if (name === "rel") return "noopener noreferrer";
    if (name === "aria-label") return /^[A-Za-z0-9 .'-]{1,40}$/.test(value) ? value : null;
    if (/[<>"]/.test(value)) return null;
    return value;
  }
  function tokenize(html) {
    const tokens = [];
    const re = /<!--[\s\S]*?-->|<\/?([a-zA-Z][a-zA-Z0-9]*)\b([^>]*)>|([^<]+)/g;
    let match;
    while (match = re.exec(html)) {
      if (match[0].startsWith("<!--")) continue;
      if (match[3] !== void 0) {
        tokens.push({ kind: "text", value: match[3] });
        continue;
      }
      const tag = (match[1] ?? "").toLowerCase();
      const rawAttrs = match[2] ?? "";
      if (match[0].startsWith("</")) {
        tokens.push({ kind: "close", tag });
        continue;
      }
      const attrs = [];
      const attrRe = /([^\s=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
      let attrMatch;
      while (attrMatch = attrRe.exec(rawAttrs)) {
        const name = (attrMatch[1] ?? "").toLowerCase();
        const value = attrMatch[2] ?? attrMatch[3] ?? attrMatch[4] ?? "";
        attrs.push([name, value]);
      }
      const selfClosing = /\/\s*$/.test(rawAttrs) || tag === "img" || tag === "br";
      tokens.push({ kind: "open", tag, attrs, selfClosing });
    }
    return tokens;
  }
  function sanitizeHtml(input) {
    if (!input) return "";
    const tokens = tokenize(input);
    const out = [];
    const stack2 = [];
    for (const token of tokens) {
      if (token.kind === "text") {
        out.push(escapeHtml(decodeText(token.value)));
        continue;
      }
      if (!ALLOWED_TAGS.has(token.tag)) continue;
      if (token.kind === "close") {
        if (stack2.at(-1) === token.tag) {
          stack2.pop();
          out.push(`</${token.tag}>`);
        }
        continue;
      }
      const attrs = [];
      let hasBlankTarget = false;
      let hasRel = false;
      for (const [name, value] of token.attrs) {
        const clean = sanitizeAttr(token.tag, name, value);
        if (clean === null) continue;
        if (name === "target" && clean === "_blank") hasBlankTarget = true;
        if (name === "rel") hasRel = true;
        attrs.push(`${name}="${escapeHtml(clean)}"`);
      }
      if (token.tag === "a" && hasBlankTarget && !hasRel) {
        attrs.push(`rel="noopener noreferrer"`);
      }
      const attrText = attrs.length ? ` ${attrs.join(" ")}` : "";
      if (token.selfClosing) {
        out.push(`<${token.tag}${attrText} />`);
      } else {
        stack2.push(token.tag);
        out.push(`<${token.tag}${attrText}>`);
      }
    }
    while (stack2.length) {
      const tag = stack2.pop();
      if (tag) out.push(`</${tag}>`);
    }
    return out.join("");
  }

  // src/render/social.ts
  function safeHex2(value, fallback) {
    return /^#[0-9A-Fa-f]{6}$/.test(value) ? value : fallback;
  }
  function luma2(hex) {
    const raw = hex.slice(1);
    const r = Number.parseInt(raw.slice(0, 2), 16);
    const g = Number.parseInt(raw.slice(2, 4), 16);
    const b = Number.parseInt(raw.slice(4, 6), 16);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  function lightFill(brand, key) {
    switch (key) {
      case "primary":
        return safeHex2(brand.primary, "#0B3D2E");
      case "accent":
        return safeHex2(brand.accent, "#C45C26");
      case "muted":
        return safeHex2(brand.muted, "#4B5B60");
      case "ink":
        return safeHex2(brand.ink, "#121715");
      default: {
        const exhaustive = key;
        return exhaustive;
      }
    }
  }
  function colorOf(brand, key, appearance, darkColors, badge) {
    if (appearance === "dark" && badge) {
      const icon2 = safeHex2(darkColors.icon, "");
      if (icon2 && luma2(icon2) <= 140) return icon2;
      const fill = lightFill(brand, key);
      return luma2(fill) <= 160 ? fill : "#344054";
    }
    if (appearance === "dark") {
      switch (key) {
        case "primary":
          return darkColors.link;
        case "accent":
          return safeHex2(brand.accent, "#C45C26");
        case "muted":
          return darkColors.muted;
        case "ink":
          return darkColors.icon;
        default: {
          const exhaustive = key;
          return exhaustive;
        }
      }
    }
    switch (key) {
      case "primary":
        return safeHex2(brand.primary, "#0B3D2E");
      case "accent":
        return safeHex2(brand.accent, "#C45C26");
      case "muted":
        return safeHex2(brand.muted, "#4B5B60");
      case "ink":
        return safeHex2(brand.ink, "#121715");
      default: {
        const exhaustive = key;
        return exhaustive;
      }
    }
  }
  function resolveSocialHref(item2, person, brand) {
    if (item2.link.kind === "url") return isHttpsUrl(item2.link.url) ? item2.link.url.trim() : "";
    const token = item2.link.token;
    const merged = mergeText(`{{${token}}}`, person, brand).trim();
    return safeUrl(merged);
  }
  function monoFolder(color, appearance) {
    if (appearance === "dark" && color === "ink") return "dark-ink";
    if (appearance === "dark" && color === "muted") return "dark-muted";
    return color;
  }
  function brandSocialIconSrc(network) {
    return `/static/designer/social/brand/${network}.png`;
  }
  function socialIconSrc(item2, block, appearance) {
    const network = item2.network;
    switch (block.iconStyle) {
      case "brand":
        return brandSocialIconSrc(network);
      case "mono":
        return `/static/designer/social/mono/${monoFolder(block.color, appearance)}/${network}.png`;
      case "badge-circle":
      case "badge-square":
        return `/static/designer/social/white/${network}.png`;
      default: {
        const exhaustive = block.iconStyle;
        return exhaustive;
      }
    }
  }
  function renderSocialBlock(block, person, brand, appearance, darkMode = defaultDarkModeColors()) {
    const badgeStyle = block.iconStyle === "badge-circle" || block.iconStyle === "badge-square";
    const fill = colorOf(brand, block.color, appearance, resolveDarkModeColors(darkMode, brand), badgeStyle);
    const items = block.networks.map((item2) => {
      const href = resolveSocialHref(item2, person, brand);
      const url = safeUrl(href);
      if (!url) return "";
      const label = networkInfo(item2.network).label;
      const src = socialIconSrc(item2, block, appearance);
      const badge = badgeStyle;
      const iconSize = badge ? Math.max(10, Math.round(block.size * 0.62)) : block.size;
      const image = `<img src="${escapeHtml(src)}" alt="${escapeHtml(label)}" width="${iconSize}" height="${iconSize}" style="display:block;border:0;width:${iconSize}px;height:${iconSize}px" />`;
      const radius = block.iconStyle === "badge-circle" ? "border-radius:50%;" : "";
      const body = badge ? `<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse"><tr><td align="center" valign="middle" width="${block.size}" height="${block.size}" style="background:${fill};${radius}width:${block.size}px;height:${block.size}px">${image}</td></tr></table>` : image;
      return `<td style="padding-right:${block.iconGap}px"><a href="${escapeHtml(url)}" aria-label="${label}" style="text-decoration:none" target="_blank" rel="noopener noreferrer">${body}</a></td>`;
    }).filter(Boolean);
    if (!items.length) return "";
    return `<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse"><tr>${items.join("")}</tr></table>`;
  }

  // src/render/html.ts
  var DARK_SURFACE = "#1C2426";
  var LIGHT_SURFACE = "#FFFFFF";
  var LOGO_PLATE = "#F4F6F6";
  function mediaPlaceholder(label, width, height) {
    return `<span style="display:inline-flex;align-items:center;justify-content:center;box-sizing:border-box;width:${width}px;height:${height}px;border:1px dashed #9AA6A1;border-radius:4px;background:#F4F6F6;color:#5F6965;font:500 11px Arial, Helvetica, sans-serif">${escapeHtml(label)}</span>`;
  }
  function safeHex3(value, fallback) {
    return /^#[0-9A-Fa-f]{6}$/.test(value) ? value : fallback;
  }
  function safeFontStack(value) {
    return /^[A-Za-z0-9 ,'-]+$/.test(value) ? value : "Arial, Helvetica, sans-serif";
  }
  function colorOf2(paint, key) {
    if (isHexColor(key)) return key;
    const token = isBrandColor(key) ? key : "ink";
    if (paint.appearance === "dark") {
      switch (token) {
        case "primary":
          return paint.darkColors.link;
        case "accent":
          return safeHex3(paint.brand.accent, "#C45C26");
        case "muted":
          return paint.darkColors.muted;
        case "ink":
          return paint.darkColors.text;
        default: {
          const exhaustive = token;
          return exhaustive;
        }
      }
    }
    switch (token) {
      case "primary":
        return safeHex3(paint.brand.primary, "#0B3D2E");
      case "accent":
        return safeHex3(paint.brand.accent, "#C45C26");
      case "muted":
        return safeHex3(paint.brand.muted, "#4B5B60");
      case "ink":
        return safeHex3(paint.brand.ink, "#121715");
      default: {
        const exhaustive = token;
        return exhaustive;
      }
    }
  }
  function fontOf(brand, key) {
    switch (key) {
      case "brand":
        return safeFontStack(brand.fontStack);
      case "arial":
        return "Arial, Helvetica, sans-serif";
      case "georgia":
        return "Georgia, Times, serif";
      default: {
        const exhaustive = key;
        return exhaustive;
      }
    }
  }
  function hidden(visibility, paint) {
    if (paint.variantReply && visibility.hideOnReply) return true;
    if (paint.mobile && visibility.hideOnMobile) return true;
    return false;
  }
  function cellStyle(block, paint) {
    const pad = block.spacing.padding + block.spacing.margin;
    return [
      `color:${colorOf2(paint, block.style.color)}`,
      `font-family:${fontOf(paint.brand, block.style.font)}`,
      `font-size:${block.style.fontSize}px`,
      `font-weight:${block.style.fontWeight}`,
      `text-align:${block.style.align}`,
      `line-height:${block.style.lineHeight}`,
      `letter-spacing:${block.style.letterSpacing}px`,
      `padding:${Math.max(pad, 2)}px ${pad}px`
    ].join(";");
  }
  function personValue(person, field4, brand) {
    if (field4 === "website_url") return person.website_url || brand.websiteUrl;
    if (field4 in person) {
      const value = person[field4];
      return typeof value === "string" ? value : "";
    }
    return "";
  }
  function imageSrc(source, custom, paint, kind) {
    if (source === "custom") return safeImageSrc(custom);
    if (kind === "logo" || source === "brand") return safeImageSrc(paint.brand.logoUrl);
    return safeImageSrc(paint.person.photo_url);
  }
  function wrapLink(href, inner, paint) {
    const url = safeUrl(mergeText(href, paint.person, paint.brand));
    if (!url) return inner;
    return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${inner}</a>`;
  }
  function renderBlock(block, paint, cell) {
    if (hidden(block.visibility, paint)) return "";
    const style = cellStyle(block, paint);
    switch (block.type) {
      case "logo": {
        const src = imageSrc(block.source, block.src, paint, "logo");
        if (!src) {
          return paint.galleryPlaceholders ? mediaPlaceholder("Logo", block.width, Math.max(24, Math.round(block.width * 0.45))) : "";
        }
        const alt = escapeHtml(mergeText(block.alt, paint.person, paint.brand) || paint.brand.company);
        const w = Math.min(block.width, cell);
        const radius = block.radius ? `border-radius:${block.radius}px;` : "";
        const image = `<img src="${escapeHtml(src)}" alt="${alt}" width="${w}" style="display:block;border:0;width:${w}px;height:auto;${radius}" />`;
        const plated = paint.appearance === "dark" && paint.brand.logoDarkOnTransparent ? `<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;display:inline-table"><tr><td style="background:${LOGO_PLATE};padding:4px;line-height:0;width:${w}px">${image}</td></tr></table>` : paint.appearance === "dark" ? `<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse"><tr><td style="background:${DARK_SURFACE};padding:6px">${image}</td></tr></table>` : image;
        return wrapLink(block.href || block.style.link, plated, paint);
      }
      case "photo": {
        const src = imageSrc(block.source, block.src, paint, "photo");
        if (!src) {
          return paint.galleryPlaceholders ? mediaPlaceholder("Photo", block.size, block.size) : "";
        }
        const alt = escapeHtml(mergeText(block.alt, paint.person, paint.brand) || paint.person.display_name);
        const radius = `border-radius:${block.radius}px;`;
        const body = `<img src="${escapeHtml(src)}" alt="${alt}" width="${block.size}" height="${block.size}" style="display:block;border:0;width:${block.size}px;height:${block.size}px;${radius}" />`;
        return wrapLink(block.href || block.style.link, body, paint);
      }
      case "text": {
        const text2 = joinedText(block.content, paint.person, paint.brand);
        if (!text2) return "";
        const body = escapeHtml(text2).replace(/\n/g, "<br>");
        return wrapLink(block.style.link, body, paint);
      }
      case "contact": {
        const parts = block.fields.map((field4) => {
          const value = personValue(paint.person, field4, paint.brand).trim();
          if (!value) return "";
          const prefix = `${block.icons ? "\u2022 " : ""}${contactLabel(field4, block.labelStyle)}`;
          const label = `${escapeHtml(prefix)}${escapeHtml(value)}`;
          const url = field4 === "website_url" ? safeUrl(value) : "";
          return url ? `<a href="${escapeHtml(url)}" style="color:${colorOf2(paint, block.style.color)};text-decoration:none" target="_blank" rel="noopener noreferrer">${label}</a>` : label;
        }).filter(Boolean);
        if (!parts.length) return "";
        const separator = block.separator.replaceAll(" ", "\xA0") || "\xA0\xB7\xA0";
        return parts.join(block.layout === "stack" ? "<br />" : escapeHtml(separator));
      }
      case "social":
        return renderSocialBlock(block, paint.person, paint.brand, paint.appearance, paint.darkColors);
      case "banner": {
        const label = escapeHtml(mergeText(block.label, paint.person, paint.brand) || "Learn more");
        const img = safeImageSrc(block.imageUrl || (block.mode === "image" ? paint.brand.bannerUrl : ""));
        const inner = block.mode === "image" && img ? `<img src="${escapeHtml(img)}" alt="${label}" width="${cell}" style="display:block;border:0;width:${cell}px;height:auto" />` : `<span style="display:inline-block;background:${colorOf2({ ...paint, appearance: "light" }, block.background)};color:#F2F4F7;padding:${block.padY}px ${block.padX}px;font-family:${fontOf(paint.brand, block.style.font)};font-size:${block.style.fontSize}px;font-weight:700">${label}</span>`;
        return wrapLink(block.href || block.style.link, inner, paint);
      }
      case "legal": {
        return escapeHtml(paint.brand.disclaimer);
      }
      case "divider": {
        const width = Math.round(cell * block.widthPercent / 100);
        const color = colorOf2(paint, block.style.color);
        return `<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="${width}" style="border-collapse:collapse;width:${width}px"><tr><td style="border-top:${block.thickness}px ${block.lineStyle} ${color};font-size:1px;line-height:1px;height:${block.thickness}px;width:${width}px">\xA0</td></tr></table>`;
      }
      case "spacer":
        return `<span style="font-size:0;line-height:${block.height}px">\xA0</span>`;
      default: {
        const exhaustive = block;
        return exhaustive;
      }
    }
  }
  function paintBackground(background, paint) {
    if (!background || paint.appearance !== "dark") return background;
    const hex = background.trim().toUpperCase();
    if (!/^#[0-9A-F]{6}$/.test(hex)) return background;
    const n = Number.parseInt(hex.slice(1), 16);
    const r = n >> 16;
    const g = n >> 8 & 255;
    const b = n & 255;
    if ((r * 299 + g * 587 + b * 114) / 1e3 >= 200) return DARK_SURFACE;
    return background;
  }
  function boxCss(background, borderWidth, borderColor, padding, margin, paint) {
    const parts = [`padding:${padding + margin}px`];
    const fill = paintBackground(background, paint);
    if (fill) parts.push(`background:${fill}`);
    if (borderWidth > 0) parts.push(`border:${borderWidth}px solid ${borderColor || "#D0D5DD"}`);
    return parts.join(";");
  }
  function columnHasContent(column, paint, widthPx) {
    return column.blocks.some((block) => Boolean(renderBlock(block, paint, widthPx)));
  }
  function renderColumn(column, paint, widthPx, valign) {
    const inner = column.blocks.map((block) => {
      let html = renderBlock(block, paint, widthPx);
      if (block.style.align !== "left" && block.type !== "social") html = html.replace("display:block;", "display:inline-block;vertical-align:top;");
      return html ? `<tr><td align="${block.style.align}" style="${cellStyle(block, paint)}">${html}</td></tr>` : "";
    }).join("");
    if (!inner) return "";
    const table = `<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="border-collapse:collapse;width:100%">${inner}</table>`;
    return `<td width="${widthPx}" valign="${column.valign === "top" ? valign : column.valign}" style="width:${widthPx}px;${boxCss(column.background, column.borderWidth, column.borderColor, column.spacing.padding, column.spacing.margin, paint)}">${table}</td>`;
  }
  function renderRow(row, paint) {
    if (hidden(row.visibility, paint)) return "";
    const live = row.columns.filter((column) => columnHasContent(column, paint, Math.max(24, Math.round(paint.width * column.width / 100))));
    if (!live.length) return "";
    const gapTotal = row.gap * Math.max(0, live.length - 1);
    const usable = paint.width - gapTotal;
    const totalWeight = live.reduce((sum, column) => sum + column.width, 0) || 100;
    const cells = [];
    const widths = live.map((column) => Math.max(24, Math.round(usable * column.width / totalWeight)));
    const drift = usable - widths.reduce((sum, width) => sum + width, 0);
    if (widths.length) widths[widths.length - 1] = Math.max(24, (widths[widths.length - 1] ?? 24) + drift);
    live.forEach((column, index) => {
      const widthPx = widths[index] ?? 24;
      const cell = renderColumn(column, paint, widthPx, row.valign);
      if (!cell) return;
      if (cells.length && row.gap > 0) {
        cells.push(`<td width="${row.gap}" style="width:${row.gap}px;font-size:0;line-height:0">\xA0</td>`);
      }
      cells.push(cell);
    });
    if (!cells.length) return "";
    return `<tr><td valign="${row.valign}" style="${boxCss(row.background, row.borderWidth, row.borderColor, row.spacing.padding, row.spacing.margin, paint)}"><table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="border-collapse:collapse;width:100%"><tr>${cells.join("")}</tr></table></td></tr>`;
  }
  function renderRows(rows, options) {
    const paint = {
      person: options.person,
      brand: options.brand,
      appearance: options.appearance === "dark" ? "dark" : "light",
      mobile: options.mobile === true,
      variantReply: options.variant === "reply",
      darkColors: resolveDarkModeColors(options.darkMode ?? defaultDarkModeColors(), options.brand),
      width: options.width ?? TABLE_WIDTH,
      galleryPlaceholders: options.galleryPlaceholders === true
    };
    const surface = paint.appearance === "dark" ? DARK_SURFACE : LIGHT_SURFACE;
    const body = rows.map((row) => renderRow(row, paint)).join("");
    return sanitizeHtml(
      `<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="${paint.width}" style="border-collapse:collapse;width:${options.fluid ? "100%" : `${paint.width}px`};background:${surface}">${body}</table>`
    );
  }
  function renderHtml(doc2, options) {
    const rows = options.variant === "reply" && hasBlocks(doc2.reply) ? doc2.reply : doc2.newMessage;
    return renderRows(rows, { ...options, darkMode: options.darkMode ?? doc2.darkMode });
  }

  // src/editor/dom.ts
  function el(tag, attrs = {}, text2 = "") {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text2) node.textContent = text2;
    return node;
  }
  function isTypingTarget(target) {
    if (!(target instanceof HTMLElement)) return false;
    if (target instanceof HTMLInputElement && (target.type === "range" || target.type === "file" || target.type === "checkbox")) {
      return false;
    }
    if (target.isContentEditable) return true;
    return Boolean(target.closest("input, textarea, select"));
  }

  // src/editor/icons.ts
  var PATHS = {
    logo: ["M4 6h16v12H4V6zm2 2v8h12V8H6z", "M8 10h8v1.5H8V10zm0 3h5v1.5H8V13z"],
    photo: ["M12 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6z", "M6.5 19c.7-3.2 2.8-5 5.5-5s4.8 1.8 5.5 5H6.5z"],
    text: ["M6 6h12v2.2h-4.7V18h-2.6V8.2H6V6z"],
    contact: ["M5 6h3v3H5V6zm5 0.6h9v1.8h-9V6.6z", "M5 11h3v3H5v-3zm5 0.6h9v1.8h-9v-1.8z", "M5 16h3v3H5v-3zm5 0.6h7v1.8h-7v-1.8z"],
    social: ["M7 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4z", "M17 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4z", "M12 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"],
    banner: ["M3 8h18v8H3V8zm2 2v4h14v-4H5z", "M8 11h8v2H8v-2z"],
    legal: ["M7 3h7l5 5v13H7V3zm7 1.8V9h4.2L14 4.8z", "M9 12h8v1.6H9V12zm0 3.2h6v1.6H9v-1.6z"],
    divider: ["M4 11h16v2H4v-2z"],
    spacer: ["M11 3h2v5h-2V3zm0 13h2v5h-2v-5z", "M7 11h10v2H7v-2z"],
    columns: ["M4 5h7v14H4V5zm9 0h7v14h-7V5z"],
    grip: ["M8 6h2.2v2.2H8V6zm5.8 0H16v2.2h-2.2V6z", "M8 10.9h2.2v2.2H8v-2.2zm5.8 0H16v2.2h-2.2v-2.2z", "M8 15.8h2.2V18H8v-2.2zm5.8 0H16V18h-2.2v-2.2z"],
    up: ["M12 6l6 7h-4v5h-4v-5H6l6-7z"],
    down: ["M12 18l-6-7h4V6h4v5h4l-6 7z"],
    copy: ["M8 7h9v11H8V7zm-3 3h2v9h8v2H5V10z"],
    trash: ["M9 4h6l1 2h4v2H4V6h4l1-2zm-2 6h10l-1 10H8L7 10z"],
    undo: ["M8 7H5v3", "M5.4 9.2A7 7 0 1 1 6 16.5"],
    redo: ["M16 7h3v3", "M18.6 9.2A7 7 0 1 0 18 16.5"],
    history: ["M12 7v5l3 2", "M12 4a8 8 0 1 1-7.4 5"]
  };
  function icon(name, size = 18) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", String(size));
    svg.setAttribute("height", String(size));
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    for (const d of PATHS[name]) {
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", d);
      if (name === "undo" || name === "redo" || name === "history") {
        path.setAttribute("fill", "none");
        path.setAttribute("stroke", "currentColor");
        path.setAttribute("stroke-width", "1.8");
        path.setAttribute("stroke-linecap", "round");
        path.setAttribute("stroke-linejoin", "round");
      } else {
        path.setAttribute("fill", "currentColor");
      }
      svg.append(path);
    }
    return svg;
  }

  // src/editor/zoom.ts
  var ZOOM_LEVELS = [100, 125, 150];
  var DEFAULT_ZOOM = 125;
  var ZOOM_STORAGE_KEY = "sod-zoom";
  function zoomClass(zoom) {
    return zoom === "fit" ? "sod-zoom-fit" : `sod-zoom-${zoom}`;
  }
  function isZoomLevel(value) {
    return value === "fit" || ZOOM_LEVELS.includes(value);
  }
  function parseStoredZoom(raw) {
    if (raw === "fit") return "fit";
    const numeric = Number(raw);
    return isZoomLevel(numeric) ? numeric : DEFAULT_ZOOM;
  }
  function readStoredZoom(storage = globalThis.sessionStorage) {
    if (!storage) return DEFAULT_ZOOM;
    try {
      return parseStoredZoom(storage.getItem(ZOOM_STORAGE_KEY));
    } catch {
      return DEFAULT_ZOOM;
    }
  }
  function storeZoom(zoom, storage = globalThis.sessionStorage) {
    if (!storage) return;
    try {
      storage.setItem(ZOOM_STORAGE_KEY, String(zoom));
    } catch {
    }
  }

  // src/editor/canvas.ts
  function payloadOf(event) {
    return event.dataTransfer?.getData("text/plain") ?? "";
  }
  function markDrop(node, target, actions) {
    node.addEventListener("dragover", (event) => {
      event.preventDefault();
      event.stopPropagation();
      node.classList.add("is-over");
    });
    node.addEventListener("dragleave", () => node.classList.remove("is-over"));
    node.addEventListener("drop", (event) => {
      event.preventDefault();
      event.stopPropagation();
      node.classList.remove("is-over");
      const payload = payloadOf(event);
      if (payload) actions.drop(payload, target);
    });
  }
  function insertion(label, target, actions) {
    const zone = el("div", { class: "sod-insert", "aria-label": label });
    markDrop(zone, target, actions);
    return zone;
  }
  function renderCanvas(state, actions) {
    const zoom = state.zoom ?? DEFAULT_ZOOM;
    const pane = el("div", {
      class: `sod-canvas${state.appearance === "dark" ? " dark-stage" : ""} ${zoomClass(state.mobile ? 100 : zoom)}`.trim()
    });
    const note = state.mobile ? "Narrow layout preview." : state.appearance === "dark" ? "Dark mode simulation. Table, text, and logo plate are remapped. This is not a real client." : "Editing canvas. Tables and fixed widths only. Use the preview below to see the HTML SignOps sends.";
    const sample = state.samplePerson ? ` ${state.person.display_name || "Sample person"}${state.person.job_title ? ` \xB7 ${state.person.job_title}` : ""} \xB7 sample data.` : "";
    pane.append(el("p", { class: "sod-note" }, `${note}${sample}`));
    const stage = el("div", { class: "sod-stage" });
    const mail = el("div", { class: `sod-mail${state.mobile ? " mobile" : ""}${state.appearance === "dark" ? " dark" : ""}` });
    const bar = el("div", { class: "sod-mail-bar" });
    bar.append(el("span", { class: "sod-mail-dot" }), el("span", { class: "sod-mail-dot" }), el("span", { class: "sod-mail-dot" }));
    bar.append(el("span", { class: "sod-mail-title" }, "Message"));
    const body = el("div", { class: "sod-mail-body" });
    body.append(el("p", { class: "sod-note" }, "To: partner@external.example \xB7 Subject: Q1 plan"));
    const drop = el("div", { class: "sod-drop" });
    drop.addEventListener("dragover", (event) => {
      event.preventDefault();
      pane.closest(".sod-root")?.classList.add("sod-dragging");
    });
    drop.addEventListener("dragleave", (event) => {
      if (event.target === drop) pane.closest(".sod-root")?.classList.remove("sod-dragging");
    });
    drop.addEventListener("drop", () => pane.closest(".sod-root")?.classList.remove("sod-dragging"));
    drop.append(insertion("Insert row at start", { kind: "row", index: 0 }, actions));
    state.rows.forEach((row, rowIndex) => {
      drop.append(renderRow2(row, rowIndex, state, actions));
      drop.append(insertion("Insert row", { kind: "row", index: rowIndex + 1 }, actions));
    });
    if (!state.rows.length) drop.append(el("p", { class: "sod-empty" }, "Drop a block here to start the signature."));
    body.append(drop);
    mail.append(bar, body);
    stage.append(mail);
    const sizer = el("div", { class: "sod-stage-sizer" });
    sizer.append(stage);
    pane.append(sizer);
    if (!state.mobile && actions.setZoom) {
      const zoomBar = el("div", { class: "sod-zoom-float sod-tab-track", role: "group", "aria-label": "Canvas zoom" });
      zoomBar.append(el("span", { class: "sod-zoom-label" }, "Zoom"));
      for (const level of [...ZOOM_LEVELS, "fit"]) {
        const label = level === "fit" ? "Fit" : `${level}%`;
        const btn = el("button", { class: "sod-tab", type: "button" }, label);
        btn.setAttribute("aria-pressed", zoom === level ? "true" : "false");
        btn.addEventListener("click", () => actions.setZoom?.(level));
        zoomBar.append(btn);
      }
      pane.append(zoomBar);
    }
    return pane;
  }
  function renderRow2(row, rowIndex, state, actions) {
    const hasBg = isHexColor(row.background);
    const wrap = el("div", { class: `sod-layout-row${state.selectedRowId === row.id ? " selected" : ""}${hasBg ? " has-bg" : ""}` });
    if (hasBg) wrap.style.background = row.background;
    const chrome = el("button", {
      class: "sod-row-handle",
      type: "button",
      draggable: "true",
      "aria-label": `Select row ${rowIndex + 1}`,
      "data-hint": "Drag to reorder row"
    }, `Row ${rowIndex + 1}`);
    chrome.addEventListener("click", () => actions.selectRow(row.id));
    chrome.addEventListener("dragstart", (event) => {
      event.dataTransfer?.setData("text/plain", `row:${row.id}`);
      wrap.closest(".sod-root")?.classList.add("sod-dragging");
    });
    chrome.addEventListener("dragend", () => wrap.closest(".sod-root")?.classList.remove("sod-dragging"));
    const cols = el("div", { class: "sod-layout-cols" });
    cols.style.background = row.background;
    cols.style.padding = `${row.spacing.padding}px`;
    cols.style.gridTemplateColumns = row.columns.map((column) => `${column.width}fr`).join(" 8px ");
    row.columns.forEach((column, columnIndex) => {
      const col = el("div", { class: `sod-layout-col${state.selectedColumnId === column.id ? " selected" : ""}` });
      col.style.background = column.background;
      col.style.padding = `${column.spacing.padding}px`;
      if (column.borderWidth) col.style.border = `${column.borderWidth}px solid ${column.borderColor || "#D0D5DD"}`;
      const valign = column.valign === "top" ? row.valign : column.valign;
      col.style.alignSelf = valign === "middle" ? "center" : valign === "bottom" ? "end" : "start";
      col.addEventListener("click", (event) => {
        if (event.target === col) actions.selectColumn(column.id);
      });
      markDrop(col, { kind: "stack", columnId: column.id, index: column.blocks.length }, actions);
      col.append(insertion("Drop at start of column", { kind: "stack", columnId: column.id, index: 0 }, actions));
      column.blocks.forEach((block, blockIndex) => {
        col.append(renderBlock2(block, state, actions, Math.round(TABLE_WIDTH * column.width / 100)));
        col.append(insertion("Drop in column", { kind: "stack", columnId: column.id, index: blockIndex + 1 }, actions));
      });
      if (!column.blocks.length) {
        const empty = el("div", { class: "sod-col-empty" }, "Drop here");
        markDrop(empty, { kind: "stack", columnId: column.id, index: 0 }, actions);
        col.append(empty);
      }
      cols.append(col);
      if (columnIndex < row.columns.length - 1) cols.append(divider2(row, columnIndex, cols, actions));
    });
    wrap.append(chrome, cols);
    return wrap;
  }
  function divider2(row, index, cols, actions) {
    const handle = el("button", { class: "sod-split", type: "button", "aria-label": "Drag to resize columns" });
    handle.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      const widths = row.columns.map((column) => column.width);
      const step = event.key === "ArrowLeft" ? -4 : 4;
      widths[index] = (widths[index] ?? 50) + step;
      widths[index + 1] = (widths[index + 1] ?? 50) - step;
      actions.resize(row.id, widths);
    });
    handle.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      const startX = event.clientX;
      const widths = row.columns.map((column) => column.width);
      let next = [...widths];
      const move = (moveEvent) => {
        const delta = (moveEvent.clientX - startX) / Math.max(1, cols.clientWidth) * 100;
        next = [...widths];
        const left = next[index] ?? 50;
        const right = next[index + 1] ?? 50;
        next[index] = left + delta;
        next[index + 1] = right - delta;
        cols.style.gridTemplateColumns = next.map((width) => `${Math.max(8, width)}fr`).join(" 8px ");
      };
      const up = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        actions.resize(row.id, next);
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    });
    return handle;
  }
  function renderBlock2(block, state, actions, width) {
    const selected = state.selectedId === block.id;
    const editing = selected && block.type === "text";
    const media = block.type === "logo" || block.type === "photo";
    const card = el("div", {
      class: `sod-block${selected ? " selected" : ""}${media ? " sod-media" : ""}`,
      draggable: editing ? "false" : "true",
      tabindex: "0",
      "data-block": block.id,
      "data-type": block.type
    });
    card.addEventListener("dragstart", (event) => {
      event.dataTransfer?.setData("text/plain", `block:${block.id}`);
      card.classList.add("dragging");
      card.closest(".sod-root")?.classList.add("sod-dragging");
      window.getSelection()?.removeAllRanges();
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      card.closest(".sod-root")?.classList.remove("sod-dragging");
      window.getSelection()?.removeAllRanges();
      actions.selectBlock("");
    });
    card.setAttribute("role", "button");
    card.setAttribute("aria-label", `${block.type} block`);
    card.addEventListener("click", (event) => {
      event.stopPropagation();
      const target = event.target;
      if (target instanceof HTMLElement && target.closest("a") && !target.closest(".sod-add-logo")) event.preventDefault();
      if (selected) return;
      actions.selectBlock(block.id);
    });
    card.addEventListener("keydown", (event) => {
      if (event.target !== card) return;
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        actions.selectBlock(block.id);
      }
    });
    const besideLeft = el("div", { class: "sod-beside left", "aria-label": "Drop to the left" });
    const besideRight = el("div", { class: "sod-beside right", "aria-label": "Drop to the right" });
    markDrop(besideLeft, { kind: "beside", blockId: block.id, side: "left" }, actions);
    markDrop(besideRight, { kind: "beside", blockId: block.id, side: "right" }, actions);
    if (selected) {
      const tag = block.type === "text" ? "Name & title" : block.type.charAt(0).toUpperCase() + block.type.slice(1);
      card.append(el("span", { class: "sod-block-tag", "aria-hidden": "true" }, tag));
    }
    const body = el("div", { class: "sod-block-body" });
    if (block.type === "logo" && !state.brand.logoUrl) {
      const add = el("a", { class: "sod-add-logo", href: "#assets" }, "Add logo");
      add.addEventListener("click", (event) => event.stopPropagation());
      body.append(add);
    } else if (editing) {
      const edit = el("div", { class: "sod-inline", contenteditable: "true", role: "textbox", "aria-label": "Edit text" });
      edit.textContent = block.content;
      const publish = () => actions.draftText(block.id, edit.textContent ?? "");
      edit.addEventListener("click", (event) => event.stopPropagation());
      edit.addEventListener("input", publish);
      edit.addEventListener("paste", (event) => {
        event.preventDefault();
        const text2 = event.clipboardData?.getData("text/plain") ?? "";
        const selection = window.getSelection();
        if (!selection || selection.rangeCount === 0) {
          edit.textContent = `${edit.textContent ?? ""}${text2}`;
        } else {
          selection.deleteFromDocument();
          selection.getRangeAt(0).insertNode(document.createTextNode(text2));
          selection.collapseToEnd();
        }
        publish();
      });
      edit.addEventListener("blur", () => actions.commitText(block.id, edit.textContent ?? ""));
      body.append(edit);
    } else {
      body.innerHTML = renderRows([rowFromBlocks([block])], {
        person: state.person,
        brand: state.brand,
        variant: state.reply ? "reply" : "newMessage",
        appearance: state.appearance,
        mobile: state.mobile,
        darkMode: state.darkMode,
        width,
        fluid: true
      });
      if (!body.querySelector("table table tr")) body.append(el("p", { class: "sod-note" }, `${block.type[0]?.toUpperCase()}${block.type.slice(1)} hidden: empty for this person`));
    }
    if (block.type === "logo" && state.warnDarkLogo) {
      body.append(
        el(
          "span",
          {
            class: "sod-logo-warn",
            title: "Logo may disappear on dark backgrounds",
            "aria-label": "Dark logo warning"
          },
          "!"
        )
      );
    }
    const mini = el("div", { class: "sod-mini", role: "toolbar", "aria-label": `${block.type} actions` });
    const action = (label, name, run, key) => {
      const btn = el("button", { type: "button", "aria-label": label, "data-hint": label });
      if (key) btn.setAttribute("data-key", key);
      btn.append(icon(name, 14));
      btn.addEventListener("click", (event) => {
        event.stopPropagation();
        run();
      });
      return btn;
    };
    mini.append(
      action("Move up", "up", () => actions.moveBlock(block.id, -1), "Alt+\u2191"),
      action("Move down", "down", () => actions.moveBlock(block.id, 1), "Alt+\u2193"),
      action("Duplicate", "copy", () => actions.duplicate(block.id), "\u2318D"),
      action("Delete", "trash", () => actions.remove(block.id), "Del")
    );
    if (block.type === "text" || block.type === "legal") {
      const bold = el("button", { type: "button", "aria-label": "Toggle bold", "data-hint": "Bold" }, "B");
      bold.addEventListener("click", (event) => {
        event.stopPropagation();
        actions.patchStyle(block.id, { bold: !block.style.bold, fontWeight: block.style.bold ? 400 : 700 });
      });
      mini.prepend(bold);
    }
    if (block.external_only) body.append(el("span", { class: "sod-badge" }, "External only"));
    card.append(besideLeft, body, besideRight, mini);
    return card;
  }

  // src/editor/editing.ts
  function createEditSession() {
    return { origin: null };
  }
  function readBlockText(doc2, variant, id) {
    const block = findBlock(activeTree(doc2, variant), id);
    if (!block || block.type !== "text" && block.type !== "legal") return null;
    return block.content;
  }
  function writeBlockText(doc2, variant, id, content) {
    const current = readBlockText(doc2, variant, id);
    if (current === null || current === content) return doc2;
    return withTree(doc2, variant, updateBlock(activeTree(doc2, variant), id, { content }));
  }
  function beginEdit(session, doc2) {
    if (!session.origin) session.origin = cloneDocument(doc2);
  }
  function draftEdit(session, doc2, variant, id, content) {
    beginEdit(session, doc2);
    return writeBlockText(doc2, variant, id, content);
  }
  function commitEdit(session, doc2) {
    const origin = session.origin;
    session.origin = null;
    if (!origin) return { changed: false, origin: null };
    return { changed: JSON.stringify(origin) !== JSON.stringify(doc2), origin };
  }

  // src/editor/fitPreview.ts
  function previewScale(available, needed) {
    if (!(available > 0) || !(needed > available)) return 1;
    return available / needed;
  }
  function fitFrame(frame) {
    const content = frame.firstElementChild;
    if (!(content instanceof HTMLElement)) return;
    content.style.transform = "none";
    content.style.width = "max-content";
    const style = getComputedStyle(frame);
    const padX = Number.parseFloat(style.paddingLeft) + Number.parseFloat(style.paddingRight);
    const padY = Number.parseFloat(style.paddingTop) + Number.parseFloat(style.paddingBottom);
    const available = frame.clientWidth - padX;
    const scale = previewScale(available, content.scrollWidth);
    if (scale === 1) {
      content.style.width = "";
      content.style.transform = "";
      const needed = content.offsetHeight + padY;
      frame.style.height = needed > frame.clientHeight ? `${Math.ceil(needed)}px` : "";
      return;
    }
    content.style.transformOrigin = "top left";
    content.style.transform = `scale(${scale})`;
    frame.style.height = `${Math.ceil(content.offsetHeight * scale + padY)}px`;
  }
  function expandZoomScroll(root, zoom, mobile) {
    const canvas = root.querySelector(".sod-canvas");
    const stage = root.querySelector(".sod-stage");
    const sizer = root.querySelector(".sod-stage-sizer");
    if (!canvas || !stage || !sizer) return;
    if (mobile || zoom === 100 || zoom === "fit") {
      sizer.style.width = "";
      sizer.style.height = "";
      return;
    }
    const scale = zoom / 100;
    sizer.style.width = `${Math.ceil(stage.offsetWidth * scale)}px`;
    sizer.style.height = `${Math.ceil(stage.offsetHeight * scale)}px`;
  }
  function fitCanvas(drop) {
    const parent = drop.parentElement;
    if (!parent) return;
    drop.style.transform = "none";
    drop.style.width = "";
    parent.style.height = "";
    const needed = drop.scrollWidth;
    const scale = previewScale(parent.clientWidth, needed);
    if (scale === 1) return;
    drop.style.width = `${needed}px`;
    drop.style.transformOrigin = "top left";
    drop.style.transform = `scale(${scale})`;
    parent.style.height = `${Math.ceil(drop.offsetHeight * scale)}px`;
  }

  // src/checks/deliverability.ts
  var SHORTENERS = ["bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly"];
  function checkDeliverability(doc2, html, brand) {
    const warnings = [];
    if (html.length > 1e4) {
      warnings.push({
        code: "html_too_large",
        blockId: null,
        message: "Rendered HTML is over 10,000 characters. Some webmail clients clip long signatures."
      });
    }
    const links = html.match(/href="/g)?.length ?? 0;
    if (links > 8) {
      warnings.push({
        code: "too_many_links",
        blockId: null,
        message: "This signature has more than 8 links. Extra links raise spam-filter scores."
      });
    }
    for (const host of SHORTENERS) {
      if (html.includes(host)) {
        warnings.push({
          code: "url_shortener",
          blockId: null,
          message: `A link uses the shortener ${host}. Use the full https URL.`
        });
      }
    }
    const trees = [...doc2.newMessage, ...doc2.reply];
    let hasImage = false;
    walkBlocks(trees, (block) => {
      if (block.type === "logo" || block.type === "photo" || block.type === "banner") hasImage = true;
      if (block.type === "text" || block.type === "legal") {
        for (const key of unknownTokens(block.content)) {
          warnings.push({
            code: "unknown_token",
            blockId: block.id,
            message: `{{${key}}} is not a known directory field.`
          });
        }
      }
      if (block.type === "banner" && block.href.includes("bit.ly")) {
        warnings.push({
          code: "url_shortener",
          blockId: block.id,
          message: "The banner link uses a URL shortener."
        });
      }
    });
    if (hasImage && doc2.reply.length === 0) {
      warnings.push({
        code: "images_without_compact",
        blockId: null,
        message: "Images are present and the reply layout is empty. Add a compact reply signature."
      });
    }
    let logoId = null;
    walkBlocks(trees, (block) => {
      if (!logoId && block.type === "logo") logoId = block.id;
    });
    if (brand.logoDarkOnTransparent && brand.logoUrl && logoId) {
      warnings.push({
        code: "dark_logo_dark_mode",
        blockId: logoId,
        message: "The logo is dark on a transparent background and may disappear in dark mode. Add a light outline or place it on a solid light background."
      });
    }
    return warnings;
  }

  // src/editor/deliverabilityPanel.ts
  function item(kind, message, action) {
    const row = el("div", { class: `sod-check-item sod-check-${kind}` });
    row.append(el("span", { class: "sod-check-dot", "aria-hidden": "true" }), el("span", { class: "sod-check-msg" }, message));
    if (action) row.append(action);
    return row;
  }
  function renderDeliverabilityPanel(doc2, person, brand, actions) {
    const html = renderHtml(doc2, { person, brand, variant: "newMessage" });
    const warnings = checkDeliverability(doc2, html, brand);
    const pane = document.createElement("details");
    pane.className = "sod-deliverability";
    pane.open = true;
    pane.setAttribute("role", "region");
    pane.setAttribute("aria-label", "Deliverability check");
    const summary = document.createElement("summary");
    summary.append(document.createTextNode("Deliverability check"));
    if (warnings.length) {
      summary.append(el("span", { class: "sod-deliverability-count" }, `${warnings.length} warning${warnings.length === 1 ? "" : "s"}`));
    }
    pane.append(summary);
    const body = el("div", { class: "sod-deliverability-body" });
    body.append(item("ok", "Width fits the Outlook desktop template"));
    const unresolved = warnings.filter((w) => w.code === "unknown_token");
    if (!unresolved.length) body.append(item("ok", `All fields resolve for ${person.display_name || person.email || "preview user"}`));
    for (const warning of warnings) {
      const fix = warning.code === "dark_logo_dark_mode" ? (() => {
        const btn = el("button", { class: "sod-btn sod-check-fix", type: "button" }, "Use light logo variant");
        btn.addEventListener("click", () => actions.useLightLogoVariant());
        return btn;
      })() : void 0;
      const row = item("warn", shortMessage(warning), fix);
      if (warning.blockId) {
        row.classList.add("is-clickable");
        row.tabIndex = 0;
        row.setAttribute("role", "button");
        row.addEventListener("click", (event) => {
          if (event.target instanceof HTMLElement && event.target.closest("button")) return;
          if (warning.blockId) actions.selectBlock(warning.blockId);
        });
        row.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            if (warning.blockId) actions.selectBlock(warning.blockId);
          }
        });
      }
      body.append(row);
    }
    if (!warnings.length) body.append(item("info", "No deliverability warnings for this layout."));
    pane.append(body);
    return pane;
  }
  function shortMessage(warning) {
    if (warning.code === "dark_logo_dark_mode") return "Logo may disappear on dark backgrounds";
    return warning.message;
  }

  // src/editor/colorPicker.ts
  var PRESETS = ["primary", "accent", "ink", "muted"];
  function colorPicker(brand, current, onPick, allowHex = true) {
    const wrap = el("div", { class: "sod-color-picker" });
    const group = el("div", { class: "sod-swatches", role: "group", "aria-label": "Brand kit color" });
    const colors = {
      primary: brand.primary,
      accent: brand.accent,
      ink: brand.ink,
      muted: brand.muted
    };
    for (const value of PRESETS) {
      const btn = el("button", {
        class: "sod-swatch",
        type: "button",
        "aria-label": value,
        "aria-pressed": current === value ? "true" : "false"
      });
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", "0 0 22 22");
      svg.setAttribute("width", "18");
      svg.setAttribute("height", "18");
      svg.setAttribute("aria-hidden", "true");
      const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      circle.setAttribute("cx", "11");
      circle.setAttribute("cy", "11");
      circle.setAttribute("r", "10");
      circle.setAttribute("fill", colors[value]);
      svg.append(circle);
      btn.append(svg);
      btn.addEventListener("click", () => onPick(value));
      group.append(btn);
    }
    const hex = el("input", {
      type: "text",
      class: "sod-hex-input",
      maxlength: "7",
      spellcheck: "false",
      placeholder: "#RRGGBB",
      "aria-label": "Custom hex color"
    });
    hex.value = isHexColor(current) ? current : "";
    hex.addEventListener("change", () => {
      const next = hex.value.trim();
      if (!isHexColor(next)) {
        hex.setAttribute("aria-invalid", "true");
        return;
      }
      hex.removeAttribute("aria-invalid");
      onPick(next);
    });
    wrap.append(group);
    if (allowHex) wrap.append(hex);
    return wrap;
  }

  // src/editor/darkModeInspector.ts
  function field(label, control) {
    const wrap = el("div", { class: "sod-field" });
    wrap.append(el("span", {}, label), control);
    if (!control.getAttribute("aria-label") && control instanceof HTMLInputElement) {
      control.setAttribute("aria-label", label);
    }
    return wrap;
  }
  function colorField(label, value, placeholder, onChange) {
    const input = el("input", { type: "text", value, placeholder });
    input.value = value;
    input.setAttribute("aria-label", label);
    input.addEventListener("change", () => {
      const next = input.value.trim();
      if (next === "") {
        onChange("");
        return;
      }
      const hex = safeHex(next);
      if (hex) onChange(hex);
    });
    return field(label, input);
  }
  function renderDarkModeInspector(pane, brand, darkMode, patchDarkMode) {
    const resolved = resolveDarkModeColors(darkMode, brand);
    pane.append(el("p", { class: "sod-label" }, "DARK MODE COLORS"));
    pane.append(el("p", { class: "sod-note" }, "Used when the reader prefers a dark theme. Empty fields use auto defaults from the brand. Icon color recolors badge fills only when it is dark enough for white icons."));
    const patch = (partial) => {
      patchDarkMode?.({ ...darkMode, ...partial });
    };
    pane.append(colorField("Text", darkMode.text, resolved.text, (text2) => patch({ text: text2 })));
    pane.append(colorField("Muted", darkMode.muted, resolved.muted, (muted) => patch({ muted })));
    pane.append(colorField("Link", darkMode.link, resolved.link, (link) => patch({ link })));
    pane.append(colorField("Icon", darkMode.icon, resolved.icon, (icon2) => patch({ icon: icon2 })));
    const reset = el("button", { class: "sod-btn", type: "button" }, "Reset to auto");
    reset.addEventListener("click", () => patchDarkMode?.(defaultDarkModeColors()));
    pane.append(reset);
  }

  // src/editor/socialInspector.ts
  function field2(label, control) {
    const wrap = el("div", { class: "sod-field" });
    wrap.append(el("span", {}, label), control);
    return wrap;
  }
  function segment(values, current, onPick) {
    const group = el("div", { class: "sod-seg", role: "group" });
    for (const value of values) {
      const btn = el("button", { type: "button" }, value);
      btn.setAttribute("aria-pressed", current === value ? "true" : "false");
      btn.addEventListener("click", () => onPick(value));
      group.append(btn);
    }
    return group;
  }
  function swatches(brand, current, onPick) {
    const group = el("div", { class: "sod-swatches", role: "group", "aria-label": "Icon color" });
    const colors = { primary: brand.primary, accent: brand.accent, ink: brand.ink, muted: brand.muted };
    for (const value of ["primary", "accent", "ink", "muted"]) {
      const btn = el("button", { class: "sod-swatch", type: "button", "aria-label": value, "aria-pressed": current === value ? "true" : "false" });
      btn.style.background = colors[value];
      btn.addEventListener("click", () => onPick(value));
      group.append(btn);
    }
    return group;
  }
  function itemRow(item2, items, patch) {
    const row = el("div", { class: "sod-social-item" });
    const head = el("div", { class: "sod-social-head" });
    head.append(el("strong", {}, networkInfo(item2.network).label));
    const up = el("button", { class: "sod-btn", type: "button", "aria-label": `Move ${networkInfo(item2.network).label} up` }, "Up");
    const down = el("button", { class: "sod-btn", type: "button", "aria-label": `Move ${networkInfo(item2.network).label} down` }, "Down");
    const remove = el("button", { class: "sod-btn", type: "button", "aria-label": `Remove ${networkInfo(item2.network).label}` }, "Remove");
    up.addEventListener("click", () => patch(moveSocialItem(items, item2.id, -1)));
    down.addEventListener("click", () => patch(moveSocialItem(items, item2.id, 1)));
    remove.addEventListener("click", () => patch(removeSocialItem(items, item2.id)));
    head.append(up, down, remove);
    row.append(head);
    const mode = item2.link.kind === "url" ? "Fixed URL" : "Profile field";
    row.append(field2("Link", segment(URL_TOKENS.includes(networkInfo(item2.network).token) ? ["Profile field", "Fixed URL"] : ["Fixed URL"], mode, (value) => {
      if (value === "Fixed URL") {
        const url = item2.link.kind === "url" ? item2.link.url : "";
        patch(patchSocialItem(items, item2.id, { link: { kind: "url", url } }));
        return;
      }
      patch(patchSocialItem(items, item2.id, { link: { kind: "token", token: networkInfo(item2.network).token } }));
    })));
    if (item2.link.kind === "token") {
      const select = el("select", { "aria-label": `${networkInfo(item2.network).label} profile field` });
      for (const token of URL_TOKENS) {
        const option = el("option", { value: token }, `{{${token}}}`);
        if (token === item2.link.token) option.selected = true;
        select.append(option);
      }
      select.addEventListener("change", () => {
        patch(patchSocialItem(items, item2.id, { link: { kind: "token", token: select.value } }));
      });
      row.append(field2("Profile field", select));
    } else {
      const input = el("input", { type: "url", value: item2.link.url, "aria-label": `${networkInfo(item2.network).label} URL` });
      input.value = item2.link.url;
      const note = el("p", { class: "sod-note" }, "Use an https URL. Company pages are fine.");
      input.addEventListener("change", () => {
        if (!isHttpsUrl(input.value)) {
          input.setAttribute("aria-invalid", "true");
          note.textContent = "Enter a full https URL.";
          return;
        }
        input.removeAttribute("aria-invalid");
        patch(patchSocialItem(items, item2.id, { link: { kind: "url", url: input.value.trim() } }));
      });
      row.append(field2("https URL", input), note);
    }
    return row;
  }
  function renderSocialInspector(pane, brand, block, patchBlock) {
    const patchNetworks = (networks) => patchBlock({ networks });
    pane.append(el("p", { class: "sod-label" }, "NETWORKS"));
    pane.append(el("p", { class: "sod-note" }, "An icon stays hidden until its profile field or https URL has a link."));
    for (const item2 of block.networks) pane.append(itemRow(item2, block.networks, patchNetworks));
    pane.append(el("p", { class: "sod-label" }, "ADD NETWORK"));
    pane.append(networkPicker(block.networks, patchNetworks));
    pane.append(field2("Icon style", segment(["Brand", "Mono", "Circle", "Square"], styleLabel(block.iconStyle), (value) => {
      if (value === "Brand") patchBlock({ iconStyle: "brand" });
      if (value === "Mono") patchBlock({ iconStyle: "mono" });
      if (value === "Circle") patchBlock({ iconStyle: "badge-circle" });
      if (value === "Square") patchBlock({ iconStyle: "badge-square" });
    })));
    if (block.iconStyle !== "brand") pane.append(field2("Icon color", swatches(brand, block.color, (color) => patchBlock({ color }))));
  }
  function networkPicker(items, patch) {
    const used = new Set(items.map((item2) => item2.network));
    const grid = el("div", { class: "sod-social-picker", role: "group", "aria-label": "Add network" });
    for (const network of SOCIAL_NETWORKS) {
      const added = used.has(network.id);
      const btn = el("button", {
        class: `sod-social-pick${added ? " is-added" : ""}`,
        type: "button",
        "aria-label": added ? `${network.label} already added` : `Add ${network.label}`
      });
      if (added) {
        btn.setAttribute("aria-disabled", "true");
        btn.title = `${network.label} is already on this signature`;
      }
      const icon2 = el("img", {
        class: "sod-social-pick-icon",
        src: brandSocialIconSrc(network.id),
        alt: "",
        width: "26",
        height: "26",
        decoding: "async"
      });
      const label = el("span", { class: "sod-social-pick-label" }, network.label);
      btn.append(icon2, label);
      if (added) btn.append(el("span", { class: "sod-social-pick-added" }, "Added"));
      if (!added) {
        btn.addEventListener("click", () => patch(addSocialItem(items, network.id)));
      }
      grid.append(btn);
    }
    return grid;
  }
  function styleLabel(style) {
    switch (style) {
      case "brand":
        return "Brand";
      case "mono":
        return "Mono";
      case "badge-circle":
        return "Circle";
      case "badge-square":
        return "Square";
      default: {
        const exhaustive = style;
        return exhaustive;
      }
    }
  }

  // src/editor/inspector.ts
  function field3(label, control) {
    const wrap = el("div", { class: "sod-field" });
    wrap.append(el("span", {}, label), control);
    if (!control.getAttribute("aria-label") && (control instanceof HTMLInputElement || control instanceof HTMLTextAreaElement || control instanceof HTMLSelectElement)) {
      control.setAttribute("aria-label", label);
    }
    return wrap;
  }
  function slider(label, value, min, max, onChange) {
    const wrap = el("div", { class: "sod-slider" });
    const input = el("input", { type: "range", min: String(min), max: String(max), value: String(value), "aria-label": label });
    const readout = el("output", {}, String(value));
    input.addEventListener("input", () => {
      readout.textContent = input.value;
    });
    input.addEventListener("change", () => {
      onChange(Number(input.value));
      document.querySelector(`.sod-slider input[aria-label="${label}"]`)?.focus();
    });
    wrap.append(input, readout);
    return field3(label, wrap);
  }
  function segment2(values, current, onPick) {
    const group = el("div", { class: "sod-seg", role: "group" });
    for (const value of values) {
      const btn = el("button", { type: "button" }, value);
      btn.setAttribute("aria-pressed", current === value ? "true" : "false");
      btn.addEventListener("click", () => onPick(value));
      group.append(btn);
    }
    return group;
  }
  function textInput(value, onChange) {
    const input = el("input", { type: "text", value });
    input.value = value;
    input.addEventListener("change", () => onChange(input.value));
    return input;
  }
  function check(label, checked, onChange) {
    const wrap = el("label", { class: "sod-check" });
    const input = el("input", { type: "checkbox" });
    input.checked = checked;
    input.addEventListener("change", () => onChange(input.checked));
    wrap.append(input, document.createTextNode(label));
    return wrap;
  }
  function spacingPreset(padding, onPick) {
    const presets = [["Compact", 4], ["Normal", 8], ["Relaxed", 16]];
    const current = presets.find(([, value]) => value === padding)?.[0] ?? "Normal";
    return segment2(presets.map(([label]) => label), current, (label) => {
      const hit = presets.find(([name]) => name === label);
      if (hit) onPick(hit[1]);
    });
  }
  var TEXT_STYLES = [
    { label: "Display", detail: "20px bold", fontSize: 20, fontWeight: 700, bold: true },
    { label: "Name", detail: "16px bold", fontSize: 16, fontWeight: 700, bold: true },
    { label: "Role", detail: "13px", fontSize: 13, fontWeight: 400, bold: false },
    { label: "Body", detail: "14px", fontSize: 14, fontWeight: 400, bold: false },
    { label: "Meta", detail: "12px", fontSize: 12, fontWeight: 400, bold: false }
  ];
  function textStylePresets(current, onPick) {
    const group = el("div", { class: "sod-seg", role: "group", "aria-label": "Text style" });
    for (const preset of TEXT_STYLES) {
      const pressed = current.fontSize === preset.fontSize && current.fontWeight === preset.fontWeight;
      const btn = el("button", { type: "button" }, `${preset.label} \xB7 ${preset.detail}`);
      btn.setAttribute("aria-pressed", pressed ? "true" : "false");
      btn.addEventListener("click", () => onPick(preset));
      group.append(btn);
    }
    return group;
  }
  function upload(body, actions, onFile) {
    const send = actions.upload;
    if (!send) return;
    const wrap = el("div", { class: "sod-upload" });
    const input = el("input", { type: "file", accept: "image/png,image/jpeg,image/gif,image/webp", "aria-label": "Upload image", class: "sod-upload-input" });
    const button = el("button", { class: "sod-btn sod-upload-btn", type: "button" }, "Upload image");
    button.addEventListener("click", () => input.click());
    input.addEventListener("change", async () => {
      const file = input.files?.[0];
      if (!file) return;
      input.disabled = true;
      button.disabled = true;
      try {
        onFile(await send(file));
      } catch {
        input.disabled = false;
        button.disabled = false;
        input.value = "";
      }
    });
    wrap.append(button, input);
    body.append(field3("Upload", wrap));
  }
  function logoWidthPreset(width, onPick) {
    const presets = [48, 72, 120];
    const current = presets.includes(width) ? String(width) : String(presets.reduce((best, n) => Math.abs(n - width) < Math.abs(best - width) ? n : best, presets[0]));
    return segment2(presets.map(String), current, (label) => onPick(Number(label)));
  }
  function shapePreset(radius, onPick) {
    const presets = [["Square", 0], ["Rounded", 8], ["Circle", 999]];
    const current = radius >= 40 ? "Circle" : radius >= 4 ? "Rounded" : "Square";
    return segment2(presets.map(([label]) => label), current, (label) => {
      const hit = presets.find(([name]) => name === label);
      if (hit) onPick(hit[1]);
    });
  }
  function renderInspector(pane, brand, selected, row, column, actions, darkMode = defaultDarkModeColors()) {
    if (selected) {
      const title = selected.type === "text" ? "Name & title" : selected.type.charAt(0).toUpperCase() + selected.type.slice(1);
      pane.append(el("p", { class: "sod-label" }, title));
      blockControls(pane, brand, selected, actions);
      return;
    }
    if (column && row) {
      pane.append(el("p", { class: "sod-label" }, "INSPECTOR \xB7 COLUMN"));
      pane.append(slider("Column padding", column.spacing.padding, 0, 24, (padding) => actions.patchColumn(column.id, { spacing: { ...column.spacing, padding } })));
      pane.append(field3("Background", textInput(column.background, (background) => actions.patchColumn(column.id, { background }))));
      pane.append(slider("Border", column.borderWidth, 0, 4, (borderWidth) => actions.patchColumn(column.id, { borderWidth })));
      pane.append(field3("Vertical align", segment2(["top", "middle", "bottom"], column.valign, (valign) => {
        if (valign === "top" || valign === "middle" || valign === "bottom") actions.patchColumn(column.id, { valign });
      })));
      return;
    }
    if (row) {
      pane.append(el("p", { class: "sod-label" }, "INSPECTOR \xB7 ROW"));
      rowControls(pane, row, actions);
      return;
    }
    pane.append(el("p", { class: "sod-label" }, "INSPECTOR"));
    pane.append(el("p", { class: "sod-note" }, "Select a block, column, or row to edit it."));
    renderDarkModeInspector(pane, brand, darkMode, actions.patchDarkMode);
  }
  function rowControls(pane, row, actions) {
    const presets = ["1", "1:1", "1:2", "2:1", "1:1:1", "1:1:1:1"];
    pane.append(field3("Widths", segment2(presets, "", (value) => actions.setPreset(row.id, value))));
    pane.append(field3("Vertical align", segment2(["top", "middle", "bottom"], row.valign, (valign) => {
      if (valign === "top" || valign === "middle" || valign === "bottom") actions.patchRow(row.id, { valign });
    })));
    pane.append(slider("Gap", row.gap, 0, 32, (gap) => actions.patchRow(row.id, { gap })));
    pane.append(slider("Row padding", row.spacing.padding, 0, 24, (padding) => actions.patchRow(row.id, { spacing: { ...row.spacing, padding } })));
    pane.append(field3("Background", textInput(row.background, (background) => actions.patchRow(row.id, { background }))));
    pane.append(check("Hide on reply", row.visibility.hideOnReply, (hideOnReply) => actions.patchRow(row.id, { visibility: { ...row.visibility, hideOnReply } })));
    pane.append(check("External recipients only", row.external_only === true, (external_only) => actions.patchRow(row.id, { external_only })));
    const actionsRow = el("div", { class: "sod-row-actions" });
    const up = el("button", { class: "sod-btn", type: "button" }, "Move up");
    const down = el("button", { class: "sod-btn", type: "button" }, "Move down");
    const dup = el("button", { class: "sod-btn", type: "button" }, "Duplicate row");
    const del = el("button", { class: "sod-btn", type: "button" }, "Delete row");
    const add = el("button", { class: "sod-btn", type: "button" }, "Add column");
    up.addEventListener("click", () => actions.moveRow(row.id, -1));
    down.addEventListener("click", () => actions.moveRow(row.id, 1));
    dup.addEventListener("click", () => actions.duplicateRow(row.id));
    del.addEventListener("click", () => actions.removeRow(row.id));
    add.addEventListener("click", () => actions.addColumn(row.id));
    actionsRow.append(up, down, dup, del, add);
    pane.append(actionsRow);
  }
  function section(title, open, build) {
    const box = document.createElement("details");
    box.className = "sod-section";
    box.open = open;
    const summary = document.createElement("summary");
    summary.textContent = title;
    const body = el("div", { class: "sod-section-body" });
    build(body);
    box.append(summary, body);
    return box;
  }
  function blockControls(pane, brand, selected, actions) {
    const patchStyle = (style) => actions.patchBlock(selected.id, { style: { ...selected.style, ...style } });
    pane.append(section("Content", true, (body) => {
      if (selected.type === "legal") {
        body.append(el("p", { class: "sod-note" }, "This block places the template's legal notice. Edit the wording under Legal notices."));
      }
      if (selected.type === "text") {
        const area = el("textarea", { rows: "3" });
        area.value = selected.content;
        area.addEventListener("input", () => actions.patchBlock(selected.id, { content: area.value }));
        area.addEventListener("blur", () => actions.commitText?.());
        body.append(field3("Text", area));
        const groups = [
          { id: "employee", title: "Employee" },
          { id: "social", title: "Social" },
          { id: "brand", title: "Brand kit" }
        ];
        const insert = section("Insert field", false, (tokenBody) => {
          for (const group of groups) {
            const tokens = FIELD_TOKENS.filter((token) => token.group === group.id);
            if (!tokens.length) continue;
            tokenBody.append(el("p", { class: "sod-label" }, group.title));
            const list = el("div", { class: "sod-tokens" });
            for (const token of tokens) {
              const chip = el("button", { class: "sod-token sod-token-friendly", type: "button" }, token.label);
              chip.title = `{{${token.key}}}`;
              chip.addEventListener("mousedown", (event) => event.preventDefault());
              chip.addEventListener("click", () => {
                const box = body.querySelector("textarea");
                const base = box?.value ?? selected.content;
                const next = `${base}{{${token.key}}}`;
                if (box) box.value = next;
                actions.patchBlock(selected.id, { content: next });
                actions.commitText?.();
              });
              list.append(chip);
            }
            tokenBody.append(list);
          }
        });
        body.append(insert);
      }
      if (selected.type === "logo" || selected.type === "photo") {
        body.append(field3("Source", segment2([selected.type === "logo" ? "brand" : "person", "custom"], selected.source, (source) => {
          if (source === "brand" || source === "person" || source === "custom") actions.patchBlock(selected.id, { source });
        })));
        upload(body, actions, (src) => actions.patchBlock(selected.id, { src, source: "custom" }));
        if (selected.type === "logo") {
          body.append(field3("Width", logoWidthPreset(selected.width, (width) => actions.patchBlock(selected.id, { width }))));
        } else {
          body.append(field3("Size", logoWidthPreset(selected.size, (size) => actions.patchBlock(selected.id, { size }))));
        }
        body.append(field3("Shape", shapePreset(selected.radius, (radius) => actions.patchBlock(selected.id, { radius }))));
        body.append(field3("Alt text", textInput(selected.alt, (alt) => actions.patchBlock(selected.id, { alt }))));
        body.append(field3("Image link", textInput(selected.href, (href) => actions.patchBlock(selected.id, { href }))));
      }
      if (selected.type === "contact") {
        const fields = CONTACT_FIELDS;
        for (const name of fields) {
          body.append(check(name, selected.fields.includes(name), (on) => {
            const next = on ? [...selected.fields, name] : selected.fields.filter((item2) => item2 !== name);
            actions.patchBlock(selected.id, { fields: next });
          }));
        }
        body.append(field3("Layout", segment2(["inline", "stack"], selected.layout, (layout) => {
          if (layout === "inline" || layout === "stack") actions.patchBlock(selected.id, { layout });
        })));
      }
      if (selected.type === "social") {
        renderSocialInspector(body, brand, selected, (patch) => actions.patchBlock(selected.id, patch));
        body.append(slider("Icon size", selected.size, 16, 36, (size) => actions.patchBlock(selected.id, { size })));
      }
      if (selected.type === "banner") {
        body.append(field3("Mode", segment2(["button", "image"], selected.mode, (mode) => {
          if (mode === "button" || mode === "image") actions.patchBlock(selected.id, { mode });
        })));
        body.append(field3("Label", textInput(selected.label, (label) => actions.patchBlock(selected.id, { label }))));
        body.append(field3("Link", textInput(selected.href, (href) => actions.patchBlock(selected.id, { href }))));
        body.append(field3("Image URL", textInput(selected.imageUrl, (imageUrl) => actions.patchBlock(selected.id, { imageUrl, mode: "image" }))));
        upload(body, actions, (imageUrl) => actions.patchBlock(selected.id, { imageUrl, mode: "image" }));
      }
      if (selected.type === "divider") {
        body.append(field3("Style", segment2(["solid", "dashed", "dotted"], selected.lineStyle, (lineStyle) => {
          if (lineStyle === "solid" || lineStyle === "dashed" || lineStyle === "dotted") actions.patchBlock(selected.id, { lineStyle });
        })));
        body.append(slider("Thickness", selected.thickness, 1, 6, (thickness) => actions.patchBlock(selected.id, { thickness })));
        body.append(slider("Width %", selected.widthPercent, 20, 100, (widthPercent) => actions.patchBlock(selected.id, { widthPercent })));
      }
      if (selected.type === "spacer") {
        body.append(slider("Height", selected.height, 4, 48, (height) => actions.patchBlock(selected.id, { height })));
      }
      if (selected.type === "text" || selected.type === "legal") {
        body.append(field3("Text style", textStylePresets(selected.style, (style) => patchStyle(style))));
      }
      if (selected.type !== "social" && selected.type !== "logo" && selected.type !== "photo") {
        body.append(field3("Color (Brand kit)", colorPicker(brand, selected.style.color, (color) => patchStyle({ color }))));
        body.append(field3("Spacing", spacingPreset(selected.spacing.padding, (padding) => {
          actions.patchBlock(selected.id, { spacing: { ...selected.spacing, padding } });
        })));
        body.append(field3("Alignment", segment2(["left", "center", "right"], selected.style.align, (align) => {
          if (align === "left" || align === "center" || align === "right") patchStyle({ align });
        })));
        if (selected.type !== "text" && selected.type !== "legal" && selected.type !== "spacer") {
          body.append(slider("Size", selected.style.fontSize, 10, 28, (fontSize) => patchStyle({ fontSize })));
        }
      }
      body.append(check("External recipients only", selected.external_only === true, (external_only) => actions.patchBlock(selected.id, { external_only })));
      if (actions.shiftColumn) {
        const moves = el("div", { class: "sod-seg" });
        const left = el("button", { class: "sod-btn", type: "button" }, "Column left");
        const right = el("button", { class: "sod-btn", type: "button" }, "Column right");
        left.addEventListener("click", () => actions.shiftColumn?.(selected.id, -1));
        right.addEventListener("click", () => actions.shiftColumn?.(selected.id, 1));
        moves.append(left, right);
        body.append(field3("Column", moves));
      }
      if (selected.type === "text" || selected.type === "legal") {
        body.append(el("p", { class: "sod-label" }, "FIELDS IN THIS BLOCK"));
        const used = el("div", { class: "sod-tokens" });
        const keys = [...selected.content.matchAll(/\{\{\s*([a-z0-9_]+)\s*\}\}/gi)].map((m) => m[1]);
        for (const key of [...new Set(keys)]) {
          used.append(el("span", { class: "sod-token" }, key));
        }
        if (!keys.length) used.append(el("span", { class: "sod-note" }, "No field tokens yet."));
        body.append(used);
      }
    }));
    const advanced = section("Advanced", actions.advancedOpen === true, (body) => {
      const textual = selected.type === "text" || selected.type === "contact" || selected.type === "legal";
      if (textual || selected.type === "banner") body.append(field3("Font", segment2(["brand", "arial", "georgia"], selected.style.font, (font) => {
        if (font === "brand" || font === "arial" || font === "georgia") patchStyle({ font });
      })));
      if (textual) {
        body.append(slider("Weight", selected.style.fontWeight, 400, 700, (fontWeight) => patchStyle({ fontWeight, bold: fontWeight >= 600 })));
        body.append(slider("Line height", Math.round(selected.style.lineHeight * 10), 10, 20, (value) => patchStyle({ lineHeight: value / 10 })));
        body.append(slider("Tracking", Math.round(selected.style.letterSpacing * 10), -10, 40, (value) => patchStyle({ letterSpacing: value / 10 })));
      }
      if (selected.type === "text") body.append(field3("Link", textInput(selected.style.link, (link) => patchStyle({ link }))));
      if (selected.type !== "spacer") body.append(slider("Padding", selected.spacing.padding, 0, 24, (padding) => actions.patchBlock(selected.id, { spacing: { ...selected.spacing, padding } })));
      if (selected.type === "contact") {
        body.append(check("Icons", selected.icons, (icons) => actions.patchBlock(selected.id, { icons })));
        body.append(field3("Separator", textInput(selected.separator, (separator) => actions.patchBlock(selected.id, { separator }))));
        body.append(field3("Labels", segment2(["none", "short", "full"], selected.labelStyle, (labelStyle) => {
          if (labelStyle === "none" || labelStyle === "short" || labelStyle === "full") actions.patchBlock(selected.id, { labelStyle });
        })));
      }
      if (selected.type === "social") {
        body.append(slider("Icon spacing", selected.iconGap, 0, 16, (iconGap) => actions.patchBlock(selected.id, { iconGap })));
      }
      if (selected.type === "banner") {
        body.append(field3("Button color", colorPicker(brand, selected.background, (background) => {
          if (background === "primary" || background === "accent" || background === "ink" || background === "muted") {
            actions.patchBlock(selected.id, { background });
          }
        }, false)));
        body.append(slider("Pad X", selected.padX, 4, 24, (padX) => actions.patchBlock(selected.id, { padX })));
        body.append(slider("Pad Y", selected.padY, 2, 20, (padY) => actions.patchBlock(selected.id, { padY })));
      }
      body.append(check("Hide on reply", selected.visibility.hideOnReply, (hideOnReply) => actions.patchBlock(selected.id, { visibility: { ...selected.visibility, hideOnReply } })));
    });
    advanced.addEventListener("toggle", () => actions.setAdvancedOpen?.(advanced.open));
    pane.append(advanced);
  }

  // src/editor/names.ts
  var PLACEHOLDER_NAMES = new Set(
    ["", "new template", "signature", "untitled", "untitled signature"].map((name) => name.trim().toLowerCase())
  );
  function isPlaceholderName(name) {
    return PLACEHOLDER_NAMES.has(name.trim().toLowerCase());
  }

  // src/editor/platform.ts
  function isApplePlatform(platform = typeof navigator === "undefined" ? "" : navigator.platform) {
    return /Mac|iPhone|iPad|iPod/i.test(platform);
  }
  function shortcutLabel(key, platform) {
    const mod = isApplePlatform(platform) ? "\u2318" : "Ctrl+";
    if (key === "redo") return isApplePlatform(platform) ? "\u21E7\u2318Z" : "Ctrl+Shift+Z";
    return `${mod}${key}`;
  }

  // src/editor/time.ts
  function formatLocalTime(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "\u2014";
    return date.toLocaleString(void 0, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZoneName: "short"
    });
  }

  // src/editor/mount.ts
  var PALETTE = [
    { type: "logo", label: "Logo" },
    { type: "photo", label: "Photo" },
    { type: "text", label: "Name & title" },
    { type: "contact", label: "Contact rows" },
    { type: "social", label: "Social icons" },
    { type: "banner", label: "Banner / CTA" },
    { type: "legal", label: "Legal text" },
    { type: "divider", label: "Divider" },
    { type: "spacer", label: "Spacer" }
  ];
  function fitEditorPreviews(root, zoom, mobile) {
    for (const frame of Array.from(root.querySelectorAll(".sod-thumb"))) fitFrame(frame);
    if (zoom === "fit" && !mobile) {
      const drop = root.querySelector(".sod-drop");
      if (drop) fitCanvas(drop);
    }
    expandZoomScroll(root, zoom, mobile);
  }
  function mountDesigner(root, options = {}) {
    const samplePerson = options.person === void 0 || options.person.is_sample === true;
    const person = options.person ?? SAMPLE_PERSON;
    let brand = { ...options.brand ?? SAMPLE_BRAND };
    const opened = options.document ? parseDocument(options.document) : blankDocument();
    let history = createHistory({ ...opened, name: options.name ?? opened.name });
    let saving = false;
    let destroyed = false;
    let reported = serializeDocument(history.present);
    const notify = () => {
      const json = serializeDocument(history.present);
      if (json === reported) return;
      reported = json;
      options.onChange?.(json);
    };
    let versions = options.document ? sampleVersionHistory(history.present) : [snapshotVersion(history.present, "Opened", { status: "current", author: "Nia Voss" })];
    let selectedVersionId = versions[0]?.id ?? null;
    let galleryPick = STARTERS.some((item2) => item2.id === "classic") ? "starter:classic" : STARTERS[0] ? `starter:${STARTERS[0].id}` : null;
    let selectedId = firstBlockId(history.present.newMessage);
    let selectedRowId = null;
    let selectedColumnId = null;
    let variant = "newMessage";
    let client = "outlook-desktop";
    let theme = "light";
    let zoom = readStoredZoom();
    let showFields = true;
    let mobilePane = "canvas";
    let showGallery = options.startInGallery ?? !options.document;
    let showHistory = false;
    let showChecks = false;
    let advancedOpen = false;
    let toolboxTab = "blocks";
    let savedNote = "";
    let published = options.published === true;
    let editingName = false;
    let namingForPublish = false;
    let focusInline = false;
    const editSession = createEditSession();
    const wrap = el("div", { class: "sod-root" });
    root.replaceChildren(wrap);
    const tree = () => activeTree(history.present, variant);
    const commitText = () => {
      const result = commitEdit(editSession, history.present);
      if (result.changed && result.origin) {
        history = {
          past: [...history.past, result.origin].slice(-50),
          present: history.present,
          future: []
        };
        published = false;
        savedNote = "";
      }
    };
    const commit = (next) => {
      commitText();
      history = pushHistory(history, next);
      savedNote = "";
      published = false;
      render();
    };
    const setTree = (next) => commit(withTree(history.present, variant, next));
    const draftText = (id, content) => {
      history = { ...history, present: draftEdit(editSession, history.present, variant, id, content) };
      const area = wrap.querySelector(".sod-pane.right textarea");
      if (area && document.activeElement !== area) area.value = content;
      const inline = wrap.querySelector(".sod-inline");
      if (inline && document.activeElement !== inline && inline.textContent !== content) inline.textContent = content;
      notify();
    };
    function render() {
      if (destroyed) return;
      notify();
      wrap.replaceChildren();
      wrap.append(topBar(), previewBar());
      wrap.append(mobileTabs());
      const grid = el("div", { class: "sod-grid", "data-pane": mobilePane });
      grid.append(toolbox(), canvas(), inspector());
      wrap.append(grid);
      if (showGallery) wrap.append(gallery());
      if (showHistory) wrap.append(historyView());
      if (namingForPublish) wrap.append(namePrompt());
      fitEditorPreviews(wrap, zoom, client === "mobile");
      if (focusInline) {
        focusInline = false;
        const inline = wrap.querySelector(".sod-inline");
        if (inline) {
          inline.focus();
          const range = document.createRange();
          range.selectNodeContents(inline);
          range.collapse(false);
          const selection = window.getSelection();
          selection?.removeAllRanges();
          selection?.addRange(range);
        }
      }
    }
    function topBar() {
      const bar = el("div", { class: "sod-top" });
      const titleWrap = el("div", { class: "sod-top-title" });
      const back = el("button", { class: "sod-back", type: "button" }, "\u2190 Templates");
      back.addEventListener("click", () => {
        commitText();
        options.onClose?.();
      });
      titleWrap.append(back, nameControl(), statusBadge());
      const actions = el("div", { class: "sod-actions" });
      const modeTrack = el("div", { class: "sod-tabs sod-tab-track" });
      for (const [id, label] of [["visual", "Visual"], ["html", "HTML"]]) {
        const btn = el("button", { class: "sod-tab", type: "button" }, label);
        btn.setAttribute("aria-pressed", id === "visual" ? "true" : "false");
        if (id === "html") {
          btn.disabled = true;
          btn.title = "HTML mode editing is not available in this build yet.";
        }
        modeTrack.append(btn);
      }
      const undoBtn = el("button", { class: "sod-icon-btn", type: "button", "aria-label": "Undo", "data-hint": "Undo", "data-key": shortcutLabel("Z") });
      undoBtn.append(icon("undo"));
      undoBtn.disabled = history.past.length === 0;
      undoBtn.addEventListener("click", () => {
        commitText();
        history = undo(history);
        render();
      });
      const redoBtn = el("button", { class: "sod-icon-btn", type: "button", "aria-label": "Redo", "data-hint": "Redo", "data-key": shortcutLabel("redo") });
      redoBtn.append(icon("redo"));
      redoBtn.disabled = history.future.length === 0;
      redoBtn.addEventListener("click", () => {
        commitText();
        history = redo(history);
        render();
      });
      const historyBtn = el("button", { class: "sod-btn", type: "button" }, "Version history");
      historyBtn.addEventListener("click", () => {
        showHistory = true;
        showGallery = false;
        render();
      });
      const sendTest = el("button", { class: "sod-btn", type: "button" }, "Send test to me");
      sendTest.disabled = true;
      sendTest.title = "Send test needs a wired SignOps endpoint.";
      const saveBtn = el("button", { class: "sod-btn primary", type: "button", "aria-label": "Publish", "data-key": shortcutLabel("S") }, "Publish");
      saveBtn.disabled = saving || showGallery;
      saveBtn.addEventListener("click", () => publish());
      actions.append(modeTrack, undoBtn, redoBtn);
      if (savedNote) actions.append(el("span", { class: "sod-save-note", role: "status" }, savedNote));
      actions.append(historyBtn, sendTest, saveBtn);
      if (options.topEnd) actions.append(options.topEnd());
      bar.append(titleWrap, actions);
      return bar;
    }
    async function persist() {
      if (saving || showGallery) return;
      commitText();
      const sent = history.present;
      saving = true;
      savedNote = "Saving\u2026";
      render();
      try {
        await options.onSave?.(serializeDocument(sent));
        if (history.present === sent) {
          versions = [snapshotVersion(sent, "Published", { status: "published" }), ...versions];
          published = true;
          savedNote = "Template saved.";
        } else {
          savedNote = "";
        }
      } catch {
        published = false;
        savedNote = "Not saved";
      }
      saving = false;
      render();
    }
    async function applyLayout(use) {
      if (hasBlocks(tree()) && options.confirmReplace && !await options.confirmReplace()) return;
      use();
    }
    function previewBar() {
      const bar = el("div", { class: "sod-bar" });
      const left = el("div", { class: "sod-bar-group" });
      const previewAs = el("button", {
        class: "sod-preview-as",
        type: "button",
        "aria-haspopup": "listbox",
        "aria-label": `Preview as ${person.display_name || person.email}`
      });
      const identity = person.display_name ? `${person.display_name}${person.job_title ? ` \xB7 ${person.job_title}` : ""}` : person.email;
      const label = samplePerson ? `${identity} \xB7 sample data` : identity;
      previewAs.append(
        el("span", { class: "sod-preview-as-label" }, "Preview as"),
        el("strong", {}, label),
        el("span", { class: "sod-preview-as-chevron", "aria-hidden": "true" }, "\u25BE")
      );
      previewAs.title = "Person picker is wired by the host console.";
      previewAs.disabled = true;
      const variantTrack = el("div", { class: "sod-tabs sod-tab-track", role: "radiogroup", "aria-label": "Message type" });
      for (const [id, label2] of [["newMessage", "New email"], ["reply", "Reply"]]) {
        const btn = el("button", { class: "sod-tab", type: "button" }, label2);
        btn.setAttribute("aria-pressed", variant === id ? "true" : "false");
        btn.addEventListener("click", () => {
          variant = id;
          selectedId = firstBlockId(activeTree(history.present, id));
          render();
        });
        variantTrack.append(btn);
      }
      left.append(previewAs, variantTrack);
      const right = el("div", { class: "sod-bar-group" });
      const clientTrack = el("div", { class: "sod-tabs sod-tab-track", role: "radiogroup", "aria-label": "Client preview" });
      for (const [id, label2] of [["outlook-desktop", "Outlook desktop"], ["outlook-web", "Outlook web"], ["mobile", "Mobile"]]) {
        const btn = el("button", { class: "sod-tab", type: "button" }, label2);
        btn.setAttribute("aria-pressed", client === id ? "true" : "false");
        btn.addEventListener("click", () => {
          client = id;
          render();
        });
        clientTrack.append(btn);
      }
      const themeTrack = el("div", { class: "sod-tabs sod-tab-track", role: "radiogroup", "aria-label": "Preview theme" });
      for (const [id, label2] of [["light", "Light"], ["dark", "Dark"]]) {
        const btn = el("button", { class: "sod-tab", type: "button" }, label2);
        btn.setAttribute("aria-pressed", theme === id ? "true" : "false");
        btn.addEventListener("click", () => {
          theme = id;
          render();
        });
        themeTrack.append(btn);
      }
      const fieldsBtn = el("button", { class: "sod-tab", type: "button" }, "Show fields");
      fieldsBtn.setAttribute("aria-pressed", showFields ? "true" : "false");
      fieldsBtn.addEventListener("click", () => {
        showFields = !showFields;
        render();
      });
      right.append(clientTrack, themeTrack, fieldsBtn);
      bar.append(left, right);
      return bar;
    }
    function mobileTabs() {
      const bar = el("div", { class: "sod-mobile-tabs sod-tab-track" });
      for (const [id, label] of [["blocks", "Blocks"], ["canvas", "Canvas"], ["style", "Style"]]) {
        const btn = el("button", { class: "sod-tab", type: "button" }, label);
        btn.setAttribute("aria-pressed", mobilePane === id ? "true" : "false");
        btn.addEventListener("click", () => {
          mobilePane = id;
          render();
        });
        bar.append(btn);
      }
      return bar;
    }
    function applyGalleryPick() {
      const [kind, id] = (galleryPick ?? "").split(":");
      if (kind === "layout") {
        const preset = LAYOUT_PRESETS.find((item2) => item2.id === id);
        if (!preset) return;
        void applyLayout(() => {
          const next = cloneDocument(history.present);
          const rows = hostRows(preset.rows(), options);
          selectedId = firstBlockId(rows);
          showGallery = false;
          commit(withTree(next, variant, rows));
        });
        return;
      }
      const starter = STARTERS.find((item2) => item2.id === id) ?? STARTERS[0];
      if (!starter) return;
      void applyLayout(() => {
        const next = hostStarter({ ...cloneDocument(starter.document), name: starter.name }, options);
        history = createHistory(next);
        versions = sampleVersionHistory(history.present);
        selectedVersionId = versions[0]?.id ?? null;
        selectedId = firstBlockId(history.present.newMessage);
        showGallery = false;
        render();
      });
    }
    function gallery() {
      const overlay = el("div", { class: "sod-modal", role: "dialog", "aria-modal": "true", "aria-label": "Choose a starting layout" });
      const panel = el("div", { class: "sod-modal-panel" });
      const head = el("div", { class: "sod-modal-head" });
      head.append(el("h2", {}, "Choose a starting layout"));
      const closeX = el("button", { class: "sod-modal-x", type: "button", "aria-label": "Close" }, "\xD7");
      const closeGallery = () => {
        showGallery = false;
        render();
      };
      closeX.addEventListener("click", closeGallery);
      head.append(closeX);
      const body = el("div", { class: "sod-modal-body" });
      body.append(
        el(
          "p",
          { class: "sod-note" },
          `Rendered with the ${brand.company || brand.name} brand kit and ${person.display_name || "sample person"}. Example data.`
        )
      );
      const grid = el("div", { class: "sod-gallery" });
      for (const starter of STARTERS) {
        const rows = variant === "reply" ? starter.document.reply : starter.document.newMessage;
        const pick = `starter:${starter.id}`;
        grid.append(
          galleryCard(pick, starter.name, starter.blurb, rows, starter.id === "classic", () => {
            galleryPick = pick;
            render();
          })
        );
      }
      for (const preset of LAYOUT_PRESETS) {
        if (preset.id === "blank") continue;
        const pick = `layout:${preset.id}`;
        grid.append(
          galleryCard(pick, preset.name, preset.blurb, preset.rows(), false, () => {
            galleryPick = pick;
            render();
          })
        );
      }
      body.append(grid);
      const footer = el("div", { class: "sod-modal-footer" });
      const close = el("button", { class: "sod-btn", type: "button" }, "Close");
      close.addEventListener("click", closeGallery);
      const use = el("button", { class: "sod-btn primary", type: "button" }, "Use layout");
      use.disabled = !galleryPick;
      use.addEventListener("click", () => applyGalleryPick());
      footer.append(close, use);
      panel.append(head, body, footer);
      overlay.append(panel);
      overlay.addEventListener("click", (event) => {
        if (event.target === overlay) closeGallery();
      });
      return overlay;
    }
    function galleryCard(id, name, blurb, rows, isDefault, onPick) {
      const selected = galleryPick === id;
      const card = el("article", { class: `sod-card${selected ? " is-selected" : ""}` });
      card.setAttribute("aria-pressed", selected ? "true" : "false");
      card.tabIndex = 0;
      card.addEventListener("click", onPick);
      card.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onPick();
        }
      });
      const head = el("div", { class: "sod-card-head" });
      head.append(el("h3", {}, name));
      if (isDefault) head.append(el("span", { class: "sod-badge sod-badge-ok" }, "Default"));
      const thumb = el("div", { class: "sod-thumb" });
      thumb.innerHTML = renderRows(rows, {
        person,
        brand,
        variant: "newMessage",
        galleryPlaceholders: !brand.logoUrl || !person.photo_url
      });
      card.append(head, el("p", { class: "sod-note" }, blurb), thumb);
      return card;
    }
    function addPaletteBlock(type) {
      const block = newBlock(type, options);
      selectedId = block.id;
      focusInline = block.type === "text" || block.type === "legal";
      setTree(appendBlock(tree(), block));
    }
    function toolbox() {
      const pane = el("div", { class: "sod-pane left" });
      const tabs = el("div", { class: "sod-toolbox-tabs sod-tab-track", role: "tablist", "aria-label": "Palette" });
      for (const [id, label] of [["blocks", "Blocks"], ["fields", "Fields"]]) {
        const btn = el("button", { class: "sod-tab", type: "button", role: "tab" }, label);
        btn.setAttribute("aria-selected", toolboxTab === id ? "true" : "false");
        btn.setAttribute("aria-pressed", toolboxTab === id ? "true" : "false");
        btn.addEventListener("click", () => {
          toolboxTab = id;
          render();
        });
        tabs.append(btn);
      }
      pane.append(tabs);
      if (toolboxTab === "fields") {
        pane.append(el("p", { class: "sod-note" }, "Drag a field chip onto a text block, or click to copy the token."));
        const chips = el("div", { class: "sod-tokens" });
        for (const token of FIELD_TOKENS.filter((item2) => item2.group === "employee" || item2.group === "brand").slice(0, 16)) {
          const chip = el("button", { class: "sod-field-chip", type: "button", draggable: "true" }, token.label);
          chip.title = `{{${token.key}}}`;
          chip.addEventListener("dragstart", (event) => {
            event.dataTransfer?.setData("text/plain", `field:{{${token.key}}}`);
          });
          chip.addEventListener("click", async () => {
            try {
              await navigator.clipboard.writeText(`{{${token.key}}}`);
              savedNote = `Copied {{${token.key}}}`;
              render();
            } catch {
              savedNote = `Token {{${token.key}}}`;
              render();
            }
          });
          chips.append(chip);
        }
        pane.append(chips);
        return pane;
      }
      pane.append(el("p", { class: "sod-label" }, "BLOCKS"));
      const palette = el("div", { class: "sod-palette" });
      for (const item2 of PALETTE) {
        const tile = el("button", { class: "sod-tool", type: "button", draggable: "true" });
        tile.append(icon(item2.type), el("span", {}, item2.label));
        tile.title = "Drag onto the canvas, or press Enter to add";
        tile.addEventListener("dragstart", (event) => {
          event.dataTransfer?.setData("text/plain", `palette:${item2.type}`);
          wrap.classList.add("sod-dragging");
        });
        tile.addEventListener("dragend", () => wrap.classList.remove("sod-dragging"));
        tile.addEventListener("click", () => addPaletteBlock(item2.type));
        tile.addEventListener("keydown", (event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            addPaletteBlock(item2.type);
          }
        });
        palette.append(tile);
      }
      const twoCol = el("button", { class: "sod-tool", type: "button" });
      twoCol.append(icon("divider"), el("span", {}, "2 columns"));
      twoCol.title = "Add a two-column row";
      twoCol.addEventListener("click", () => {
        const left = newBlock("text", options);
        const right = newBlock("contact", options);
        selectedId = left.id;
        setTree([...tree(), createRow([createColumn([left], 50), createColumn([right], 50)])]);
      });
      palette.append(twoCol);
      pane.append(palette);
      const browse = el("button", { class: "sod-btn sod-browse-layouts", type: "button" }, "Browse starter layouts");
      browse.addEventListener("click", () => {
        showGallery = true;
        showHistory = false;
        render();
      });
      pane.append(browse);
      pane.append(el("p", { class: "sod-label" }, "ROWS"));
      tree().forEach((row, index) => {
        const btn = el("button", { class: "sod-layer", type: "button" }, `Row ${index + 1} \xB7 ${row.columns.length} col`);
        btn.setAttribute("aria-selected", selectedRowId === row.id ? "true" : "false");
        btn.addEventListener("click", () => {
          commitText();
          selectedRowId = row.id;
          selectedId = null;
          selectedColumnId = null;
          render();
        });
        pane.append(btn);
      });
      return pane;
    }
    function canvas() {
      return renderCanvas(
        {
          rows: tree(),
          selectedId,
          selectedRowId,
          selectedColumnId,
          person,
          brand,
          appearance: theme,
          mobile: client === "mobile",
          reply: variant === "reply",
          darkMode: history.present.darkMode ?? defaultDarkModeColors(),
          zoom,
          showFields,
          warnDarkLogo: brand.logoDarkOnTransparent === true,
          samplePerson
        },
        {
          selectBlock: (id) => {
            commitText();
            selectedId = id || null;
            selectedRowId = null;
            selectedColumnId = null;
            focusInline = Boolean(id);
            render();
          },
          selectRow: (id) => {
            commitText();
            selectedRowId = id;
            selectedId = null;
            selectedColumnId = null;
            render();
          },
          selectColumn: (id) => {
            commitText();
            selectedColumnId = id;
            selectedId = null;
            selectedRowId = null;
            render();
          },
          draftText,
          commitText: (id, content) => {
            draftText(id, content);
            commitText();
          },
          drop: (payload, target) => applyDrop(payload, target),
          moveBlock: (id, delta) => setTree(moveBlockBy(tree(), id, delta)),
          shiftColumn: (id, delta) => setTree(shiftBlockColumn(tree(), id, delta)),
          duplicate: (id) => setTree(duplicateBlock(tree(), id)),
          remove: (id) => {
            selectedId = null;
            setTree(removeBlock(tree(), id));
          },
          resize: (rowId, widths) => setTree(setColumnWidths(tree(), rowId, widths)),
          patchStyle: (id, patch) => {
            const block = findBlock(tree(), id);
            if (!block) return;
            setTree(updateBlock(tree(), id, { style: { ...block.style, ...patch } }));
          },
          setZoom: (next) => {
            zoom = next;
            storeZoom(next);
            render();
          }
        }
      );
    }
    function applyDrop(payload, target) {
      window.getSelection()?.removeAllRanges();
      if (payload.startsWith("field:")) {
        const token = payload.slice("field:".length);
        if (target.kind === "beside" || target.kind === "stack") {
          const blockId = target.kind === "beside" ? target.blockId : void 0;
          const at = blockId ? findBlock(tree(), blockId) : null;
          if (at && (at.type === "text" || at.type === "legal")) {
            setTree(updateBlock(tree(), at.id, { content: `${at.content} ${token}`.trim() }));
            selectedId = null;
            return;
          }
        }
        const block = newBlock("text", options);
        if (block.type === "text") block.content = token;
        selectedId = null;
        setTree(placeBlock(tree(), block, target));
        return;
      }
      if (payload.startsWith("palette:")) {
        const type = payload.slice("palette:".length);
        if (!PALETTE.some((item2) => item2.type === type)) return;
        const block = newBlock(type, options);
        selectedId = null;
        setTree(placeBlock(tree(), block, target));
        return;
      }
      if (payload.startsWith("block:")) {
        const id = payload.slice("block:".length);
        selectedId = null;
        setTree(moveBlock(tree(), id, target));
        return;
      }
      if (payload.startsWith("row:") && target.kind === "row") {
        const id = payload.slice("row:".length);
        const from = tree().findIndex((row) => row.id === id);
        if (from < 0) return;
        const to = from < target.index ? target.index - 1 : target.index;
        selectedRowId = null;
        selectedId = null;
        setTree(moveRow(tree(), id, to));
      }
    }
    function inspector() {
      const pane = el("div", { class: "sod-pane right" });
      if (!showChecks) {
        const selected = selectedId ? findBlock(tree(), selectedId) : null;
        const row = selectedRowId ? findRow(tree(), selectedRowId) : null;
        const columnHit = selectedColumnId ? findColumn(tree(), selectedColumnId) : null;
        renderInspector(pane, brand, selected, row ?? columnHit?.row ?? null, columnHit?.column ?? null, {
          patchBlock: (id, patch) => {
            const keys = Object.keys(patch);
            if (keys.length === 1 && "content" in patch && typeof patch.content === "string") {
              draftText(id, patch.content);
              return;
            }
            setTree(updateBlock(tree(), id, patch));
          },
          commitText: () => {
            commitText();
          },
          upload: options.onUpload,
          advancedOpen,
          setAdvancedOpen: (open) => {
            advancedOpen = open;
          },
          patchRow: (id, patch) => setTree(updateRow(tree(), id, patch)),
          patchColumn: (id, patch) => setTree(updateColumn(tree(), id, patch)),
          patchDarkMode: (darkMode) => {
            commit({ ...history.present, darkMode, updatedAt: (/* @__PURE__ */ new Date()).toISOString() });
          },
          setPreset: (rowId, preset) => setTree(setRowPreset(tree(), rowId, preset)),
          addColumn: (rowId) => setTree(addColumn(tree(), rowId)),
          shiftColumn: (id, delta) => setTree(shiftBlockColumn(tree(), id, delta)),
          moveRow: (rowId, delta) => {
            const index = tree().findIndex((item2) => item2.id === rowId);
            setTree(moveRow(tree(), rowId, Math.max(0, index + delta)));
          },
          duplicateRow: (rowId) => setTree(duplicateRow(tree(), rowId)),
          removeRow: (rowId) => {
            selectedRowId = null;
            setTree(removeRow(tree(), rowId));
          }
        }, history.present.darkMode ?? defaultDarkModeColors());
      } else {
        pane.append(el("p", { class: "sod-label" }, "CHECKS"));
        pane.append(el("p", { class: "sod-note" }, "Deliverability lives under the inspector. Toggle Checks off to edit block properties."));
      }
      pane.append(
        renderDeliverabilityPanel(history.present, person, brand, {
          selectBlock: (id) => {
            selectedId = id;
            selectedRowId = null;
            selectedColumnId = null;
            showChecks = false;
            render();
          },
          useLightLogoVariant: () => {
            brand = { ...brand, logoDarkOnTransparent: false };
            savedNote = "Using light logo variant for this session";
            render();
          }
        })
      );
      return pane;
    }
    function historyView() {
      const drawer = el("aside", { class: "sod-history-drawer", role: "dialog", "aria-label": "Version history" });
      const head = el("div", { class: "sod-history-head" });
      head.append(el("h2", {}, "Version history"));
      const close = el("button", { class: "sod-btn", type: "button", "aria-label": "Close version history" }, "Close");
      close.addEventListener("click", () => {
        showHistory = false;
        render();
      });
      head.append(close);
      drawer.append(head);
      const body = el("div", { class: "sod-history" });
      const list = el("div", { class: "sod-history-list", role: "listbox", "aria-label": "Versions" });
      for (const version of versions) {
        const selected2 = selectedVersionId === version.id;
        const btn = el("button", { class: "sod-layer", type: "button", role: "option" });
        btn.setAttribute("aria-selected", selected2 ? "true" : "false");
        const when = formatLocalTime(version.savedAt);
        btn.append(
          el("strong", {}, version.label),
          el("span", { class: "sod-note" }, `${version.author ?? "IT admin"} \xB7 ${when}`)
        );
        if (version.status === "published") btn.append(el("span", { class: "sod-badge sod-badge-ok" }, "Published"));
        if (version.status === "current") btn.append(el("span", { class: "sod-badge" }, "Current"));
        btn.addEventListener("click", () => {
          selectedVersionId = version.id;
          render();
        });
        list.append(btn);
      }
      const detail = el("div", { class: "sod-history-detail" });
      const selected = versions.find((item2) => item2.id === selectedVersionId) ?? versions[0];
      if (selected) {
        detail.append(el("p", { class: "sod-label" }, selected.label.toUpperCase()));
        detail.append(
          el("p", { class: "sod-note" }, `${selected.author ?? "IT admin"} \xB7 ${formatLocalTime(selected.savedAt)}`)
        );
        const thumb = el("div", { class: "sod-thumb sod-history-thumb" });
        thumb.innerHTML = renderRows(selected.document.newMessage, { person, brand, variant: "newMessage" });
        detail.append(thumb);
        if (selected.summary?.length) {
          const changes = el("ul", { class: "sod-history-summary" });
          for (const line of selected.summary) changes.append(el("li", {}, line));
          detail.append(changes);
        }
        const actions = el("div", { class: "sod-history-actions" });
        const dupLabel = selected.status === "current" ? "Duplicate current draft" : "Duplicate this version";
        const dup = el("button", { class: "sod-btn", type: "button" }, dupLabel);
        dup.addEventListener("click", () => {
          const copy = cloneDocument(selected.document);
          copy.name = `${selected.document.name} copy`;
          history = createHistory(copy);
          versions = [snapshotVersion(copy, "Duplicated", { status: "current", author: "Nia Voss" }), ...versions];
          selectedVersionId = versions[0]?.id ?? null;
          selectedId = firstBlockId(copy.newMessage);
          showHistory = false;
          savedNote = "Duplicated version";
          render();
        });
        actions.append(dup);
        if (selected.status !== "current") {
          const restore = el("button", { class: "sod-btn primary", type: "button" }, "Restore as draft");
          restore.addEventListener("click", () => {
            history = createHistory(selected.document);
            versions = [
              snapshotVersion(selected.document, "Restored", { status: "current", author: "Nia Voss", summary: [`Restored ${selected.label}`] }),
              ...versions
            ];
            selectedVersionId = versions[0]?.id ?? null;
            selectedId = firstBlockId(selected.document.newMessage);
            showHistory = false;
            savedNote = "Restored version";
            render();
          });
          actions.append(restore);
        }
        detail.append(actions);
      } else {
        detail.append(el("p", { class: "sod-note" }, "No versions yet."));
      }
      body.append(list, detail);
      drawer.append(body);
      return drawer;
    }
    function statusBadge() {
      if (published) return el("span", { class: "sod-badge sod-badge-ok sod-published" }, "Published");
      return el("span", { class: "sod-draft" }, "Draft");
    }
    function nameControl() {
      if (!editingName) {
        const title = el("h2", { class: "sod-name", tabindex: "0", title: "Click to rename" }, history.present.name);
        const start = () => {
          editingName = true;
          render();
        };
        title.addEventListener("click", start);
        title.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            start();
          }
        });
        return title;
      }
      const input = el("input", {
        class: "sod-name-input",
        type: "text",
        "aria-label": "Template name",
        maxlength: "200"
      });
      input.value = history.present.name;
      const commitName = () => {
        const next = input.value.trim() || history.present.name;
        editingName = false;
        if (next !== history.present.name) {
          commit({ ...history.present, name: next, updatedAt: (/* @__PURE__ */ new Date()).toISOString() });
          return;
        }
        render();
      };
      input.addEventListener("blur", commitName);
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          input.blur();
        }
        if (event.key === "Escape") {
          event.preventDefault();
          editingName = false;
          render();
        }
      });
      queueMicrotask(() => {
        input.focus();
        input.select();
      });
      return input;
    }
    function publish() {
      commitText();
      if (isPlaceholderName(history.present.name)) {
        namingForPublish = true;
        render();
        return;
      }
      finishPublish();
    }
    function finishPublish() {
      namingForPublish = false;
      void persist();
    }
    function namePrompt() {
      const overlay = el("div", { class: "sod-modal", role: "dialog", "aria-modal": "true", "aria-label": "Name this template" });
      const panel = el("div", { class: "sod-modal-panel sod-name-prompt" });
      const head = el("div", { class: "sod-modal-head" });
      head.append(el("h2", {}, "Name this template"));
      const body = el("div", { class: "sod-modal-body" });
      body.append(el("p", { class: "sod-note" }, "Give this template a name before publishing."));
      const input = el("input", {
        class: "sod-name-input",
        type: "text",
        "aria-label": "Template name",
        maxlength: "200"
      });
      input.value = isPlaceholderName(history.present.name) ? "" : history.present.name;
      input.placeholder = "Template name";
      body.append(input);
      const footer = el("div", { class: "sod-modal-footer" });
      const cancel = el("button", { class: "sod-btn", type: "button" }, "Cancel");
      const save = el("button", { class: "sod-btn primary", type: "button" }, "Publish");
      const close = () => {
        namingForPublish = false;
        render();
      };
      const submit = () => {
        const next = input.value.trim();
        if (!next || isPlaceholderName(next)) {
          input.setAttribute("aria-invalid", "true");
          input.focus();
          return;
        }
        history = {
          ...history,
          present: { ...history.present, name: next, updatedAt: (/* @__PURE__ */ new Date()).toISOString() }
        };
        finishPublish();
      };
      cancel.addEventListener("click", close);
      save.addEventListener("click", submit);
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          submit();
        }
        if (event.key === "Escape") {
          event.preventDefault();
          close();
        }
      });
      footer.append(cancel, save);
      panel.append(head, body, footer);
      overlay.append(panel);
      overlay.addEventListener("click", (event) => {
        if (event.target === overlay) close();
      });
      queueMicrotask(() => input.focus());
      return overlay;
    }
    const scope = keyScope(wrap);
    const onKey = (event) => {
      if (showGallery || !scope.owns(event)) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if (event.target instanceof HTMLInputElement) event.target.blur();
        publish();
        return;
      }
      if (isTypingTarget(event.target) && !(event.ctrlKey || event.metaKey)) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z" && event.shiftKey) {
        event.preventDefault();
        commitText();
        history = redo(history);
        render();
        return;
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        commitText();
        history = undo(history);
        render();
        return;
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "y") {
        event.preventDefault();
        commitText();
        history = redo(history);
        render();
        return;
      }
      if (isTypingTarget(event.target)) return;
      if (event.key === "Escape") {
        selectedId = null;
        selectedRowId = null;
        selectedColumnId = null;
        render();
        return;
      }
      if ((event.key === "ArrowDown" || event.key === "ArrowUp") && !event.altKey) {
        const ids = tree().flatMap((row) => row.columns.flatMap((column) => column.blocks.map((block) => block.id)));
        if (!ids.length) return;
        event.preventDefault();
        const index = selectedId ? ids.indexOf(selectedId) : -1;
        const next = event.key === "ArrowDown" ? Math.min(ids.length - 1, index + 1) : Math.max(0, index <= 0 ? 0 : index - 1);
        selectedId = ids[next] ?? ids[0] ?? null;
        selectedRowId = null;
        selectedColumnId = null;
        render();
        return;
      }
      if (selectedRowId && (event.key === "Delete" || event.key === "Backspace")) {
        event.preventDefault();
        const id = selectedRowId;
        selectedRowId = null;
        setTree(removeRow(tree(), id));
        return;
      }
      if (selectedRowId && event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
        event.preventDefault();
        const index = tree().findIndex((row) => row.id === selectedRowId);
        setTree(moveRow(tree(), selectedRowId, Math.max(0, index + (event.key === "ArrowUp" ? -1 : 1))));
        return;
      }
      if (selectedRowId && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "d") {
        event.preventDefault();
        setTree(duplicateRow(tree(), selectedRowId));
        return;
      }
      if (!selectedId) return;
      if (event.key === "Delete" || event.key === "Backspace") {
        event.preventDefault();
        const id = selectedId;
        selectedId = null;
        setTree(removeBlock(tree(), id));
        return;
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "d") {
        event.preventDefault();
        setTree(duplicateBlock(tree(), selectedId));
        return;
      }
      if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
        event.preventDefault();
        setTree(moveBlockBy(tree(), selectedId, event.key === "ArrowUp" ? -1 : 1));
        return;
      }
      if (event.altKey && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
        event.preventDefault();
        setTree(shiftBlockColumn(tree(), selectedId, event.key === "ArrowLeft" ? -1 : 1));
      }
    };
    const onResize = () => fitEditorPreviews(wrap, zoom, client === "mobile");
    window.addEventListener("keydown", onKey);
    window.addEventListener("resize", onResize);
    render();
    return {
      load(input) {
        history = createHistory(parseDocument(input));
        selectedId = firstBlockId(history.present.newMessage);
        showGallery = false;
        render();
      },
      save() {
        commitText();
        return serializeDocument(history.present);
      },
      renderHtml(nextVariant = variant) {
        return renderHtml(history.present, { person, brand, variant: nextVariant });
      },
      destroy() {
        destroyed = true;
        window.removeEventListener("keydown", onKey);
        window.removeEventListener("resize", onResize);
        root.replaceChildren();
      }
    };
  }

  // src/checks/darkLogo.ts
  function isDarkLogoOnTransparent(image) {
    const { width, height, data } = image;
    if (width <= 0 || height <= 0 || data.length < width * height * 4) return false;
    let opaque = 0;
    let dark = 0;
    let transparent = 0;
    const total = width * height;
    for (let i = 0; i < total; i += 1) {
      const offset = i * 4;
      const r = data[offset] ?? 0;
      const g = data[offset + 1] ?? 0;
      const b = data[offset + 2] ?? 0;
      const a = data[offset + 3] ?? 0;
      if (a < 32) {
        transparent += 1;
        continue;
      }
      opaque += 1;
      const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
      if (luminance < 80) dark += 1;
    }
    if (opaque === 0) return false;
    const transparentRatio = transparent / total;
    const darkRatio = dark / opaque;
    return transparentRatio >= 0.15 && darkRatio >= 0.6;
  }

  // src/render/text.ts
  function personValue2(person, field4, brand) {
    if (field4 === "website_url") return person.website_url || brand.websiteUrl;
    if (field4 in person) {
      const value = person[field4];
      return typeof value === "string" ? value : "";
    }
    return "";
  }
  function renderBlock3(block, person, brand) {
    switch (block.type) {
      case "logo":
        return brand.company;
      case "photo":
        return "";
      case "text":
        return mergeText(block.content, person, brand).trim();
      case "contact":
        return block.fields.map((field4) => personValue2(person, field4, brand).trim()).filter(Boolean).join(block.layout === "stack" ? "\n" : block.separator);
      case "social":
        return block.networks.map((item2) => resolveSocialHref(item2, person, brand)).filter(Boolean).join("\n");
      case "banner":
        return [mergeText(block.label, person, brand), mergeText(block.href, person, brand)].filter(Boolean).join(" ");
      case "legal":
        return mergeText(block.content || brand.disclaimer, person, brand).trim();
      case "divider":
        return "---";
      case "spacer":
        return "";
      default: {
        const exhaustive = block;
        return exhaustive;
      }
    }
  }
  function renderRows2(rows, person, brand) {
    return rows.map(
      (row) => row.columns.map((column) => column.blocks.map((block) => renderBlock3(block, person, brand)).filter(Boolean).join("\n")).filter(Boolean).join("\n")
    ).filter(Boolean).join("\n");
  }
  function renderText(doc2, options) {
    const rows = options.variant === "reply" ? doc2.reply : doc2.newMessage;
    return renderRows2(rows, options.person, options.brand);
  }

  // src/api.ts
  function loadDocument(input) {
    return parseDocument(input);
  }
  function saveDocument(doc2) {
    return serializeDocument(parseDocument(doc2));
  }
  function renderSignature(request) {
    const document2 = parseDocument(request.document);
    const options = {
      person: request.person ?? SAMPLE_PERSON,
      brand: request.brand ?? SAMPLE_BRAND,
      variant: request.variant ?? "newMessage",
      appearance: request.appearance ?? "light",
      mobile: request.mobile === true
    };
    return {
      html: renderHtml(document2, options),
      text: renderText(document2, options)
    };
  }
  return __toCommonJS(index_exports);
})();
