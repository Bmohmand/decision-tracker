import type { Decision, DecisionSummary, TreeNode } from "./api";

export type Row = DecisionSummary & { file?: string };
export type PlacedNode = Omit<TreeNode, "decisions" | "children"> & {
  dir: boolean;
  decisions: Row[];
  children: PlacedNode[];
};

/** The API's tree lists every decision under its file. A module-level decision configures its
 * whole folder (spec 03), so it moves up to the folder node and keeps its file's name; a file
 * left with no decision of its own is dropped. */
export function placeModules(node: TreeNode, decisions: Decision[]): PlacedNode {
  const modules = new Set(decisions.filter((d) => d.level === "module").map((d) => d.id));
  const place = (n: TreeNode): PlacedNode => {
    const lifted: Row[] = [];
    const children: PlacedNode[] = [];
    for (const c of Object.values(n.children)) {
      if (Object.keys(c.children).length > 0) {
        children.push(place(c));
        continue;
      }
      const own = c.decisions.filter((d) => !modules.has(d.id));
      lifted.push(
        ...c.decisions.filter((d) => modules.has(d.id)).map((d) => ({ ...d, file: c.name })),
      );
      if (own.length > 0) {
        children.push({
          ...c,
          dir: false,
          count: own.length,
          stale: own.filter((d) => d.status === "stale").length,
          decisions: own,
          children: [],
        });
      }
    }
    return { ...n, dir: true, decisions: [...n.decisions, ...lifted], children };
  };
  return place(node);
}
