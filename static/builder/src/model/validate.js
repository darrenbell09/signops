import { z } from "zod";

const blockBase = {
  external_only: z.boolean().default(false),
};

const identityProps = z.object({}).prefault({});
const logoProps = z.object({ max_width: z.number().int().min(80).max(240).optional() }).prefault({});
const contactProps = z
  .object({
    fields: z.array(z.enum(["email", "phone", "mobile", "department"])).default(["email", "phone"]),
  })
  .prefault({});
const socialProps = z
  .object({
    linkedin: z.boolean().default(true),
    x: z.boolean().default(false),
    website: z.boolean().default(true),
  })
  .prefault({});
const ctaProps = z
  .object({
    label: z.string().default("{{cta_label}}"),
    url: z.string().default("{{cta_url}}"),
  })
  .prefault({});
const dividerProps = z
  .object({
    external_only_legal: z.boolean().default(false),
    show_divider: z.boolean().default(true),
  })
  .prefault({});

const columnChild = z.object({ children: z.array(z.string()).max(12) });
const columnsProps = z
  .object({
    columns: z.tuple([columnChild, columnChild]),
  })
  .prefault({ columns: [{ children: [] }, { children: [] }] });

const blockSchema = z.discriminatedUnion("type", [
  z.object({ type: z.literal("identity"), ...blockBase, props: identityProps }),
  z.object({ type: z.literal("logo"), ...blockBase, props: logoProps }),
  z.object({ type: z.literal("contact"), ...blockBase, props: contactProps }),
  z.object({ type: z.literal("social"), ...blockBase, props: socialProps }),
  z.object({ type: z.literal("cta"), ...blockBase, props: ctaProps }),
  z.object({ type: z.literal("divider_legal"), ...blockBase, props: dividerProps }),
  z.object({ type: z.literal("columns"), ...blockBase, props: columnsProps }),
]);

export const visualJsonSchema = z.object({
  version: z.literal(1),
  root: z.array(z.string()).max(24),
  blocks: z.record(z.string(), blockSchema),
});

export function validateVisualJson(doc) {
  const parsed = visualJsonSchema.safeParse(doc);
  if (!parsed.success) {
    const error = parsed.error.issues.map((issue) => issue.message).join("; ");
    return { ok: false, error };
  }
  const err = validateGraph(parsed.data);
  if (err) return { ok: false, error: err };
  return { ok: true, data: parsed.data };
}

function validateGraph(doc) {
  const ids = new Set(Object.keys(doc.blocks));
  for (const id of doc.root) {
    if (!ids.has(id)) return `Missing block ${id} in root`;
  }
  for (const [id, block] of Object.entries(doc.blocks)) {
    if (block.type === "columns") {
      const depth = columnDepth(doc, id, 0);
      if (depth > 2) return "Columns nested deeper than two levels";
      for (const col of block.props.columns) {
        for (const childId of col.children) {
          if (!ids.has(childId)) return `Column references unknown block ${childId}`;
          const child = doc.blocks[childId];
          if (child.type === "columns") {
            if (!nestedColumnsValid(doc, childId)) return "Invalid nested columns";
          }
        }
      }
    }
    if (block.type === "columns" && block.props.columns.length !== 2) {
      return "Columns block must have exactly 2 columns";
    }
  }
  return null;
}

function columnDepth(doc, id, depth) {
  const block = doc.blocks[id];
  if (!block || block.type !== "columns") return depth;
  let max = depth + 1;
  for (const col of block.props.columns) {
    for (const childId of col.children) {
      const child = doc.blocks[childId];
      if (child?.type === "columns") {
        max = Math.max(max, columnDepth(doc, childId, depth + 1));
      }
    }
  }
  return max;
}

function nestedColumnsValid(doc, columnsId) {
  const block = doc.blocks[columnsId];
  if (block.type !== "columns") return true;
  for (const col of block.props.columns) {
    for (const childId of col.children) {
      const child = doc.blocks[childId];
      if (child?.type === "columns") return false;
    }
  }
  return true;
}

export function newBlockId(blocks) {
  let n = Object.keys(blocks).length + 1;
  while (blocks[`b${n}`]) n += 1;
  return `b${n}`;
}