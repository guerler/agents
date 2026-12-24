import type { AgentFlavor } from "@galaxyproject/orbit-browser/agent";
import { runNodeSession } from "@galaxyproject/orbit-browser/node";

import { olitFlavor } from "./flavor";
import { olitLayout } from "./layout";

type Design = { name: string; without?: string[] };

declare const __DESIGN__: Design;

const HINTS = ["placed-hint", "catalog-hint"];
const LAYERS = ["terms", ...HINTS];

for (const layer of __DESIGN__.without ?? []) {
  if (!LAYERS.includes(layer)) {
    throw new Error(`a design leaves out layers among ${LAYERS.join(", ")}`);
  }
}
if (olitFlavor.annotators?.length !== HINTS.length) {
  throw new Error(`Olit's flavor no longer annotates with ${HINTS.join(" and ")}`);
}

const without = new Set(__DESIGN__.without ?? []);

const flavor: AgentFlavor = {
  ...olitFlavor,
  annotators: olitFlavor.annotators.filter((_, index) => !without.has(HINTS[index])),
  ...(without.has("terms")
    ? {
        promptSections: (input) => ({ ...olitFlavor.promptSections?.(input), terminology: [] }),
      }
    : {}),
};

void runNodeSession(flavor, olitLayout);
