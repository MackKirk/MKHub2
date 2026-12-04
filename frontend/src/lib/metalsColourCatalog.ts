import type { CoatingItem, ColourItem, MaterialItem } from '@/lib/metalsCatalogTypes';

const COLLECTION_ORDER = [
  'signature colours',
  'classic colours',
  'printed series',
  'tex series',
  'rheinzink',
];

export type ColourCatalogLeaf = {
  supplier: string;
  collection: string;
  coatingId: string;
  coatingName: string;
  materialId: string;
  materialName: string;
  colours: ColourItem[];
};

export type ColourCatalogPath = {
  supplier: string;
  collection: string;
  coatingId: string;
  materialId: string;
};

export type ColourCatalogTree = {
  suppliers: {
    key: string;
    label: string;
    collections: {
      key: string;
      label: string;
      coatings: {
        key: string;
        label: string;
        materials: {
          key: string;
          label: string;
          colours: ColourItem[];
        }[];
      }[];
    }[];
  }[];
  leaves: ColourCatalogLeaf[];
};

function norm(value: string | null | undefined, fallback: string): string {
  const v = (value || '').trim();
  return v || fallback;
}

function compareLabel(a: string, b: string, preferredOrder: string[] = []): number {
  const ai = preferredOrder.indexOf(a.toLowerCase());
  const bi = preferredOrder.indexOf(b.toLowerCase());
  if (ai !== -1 || bi !== -1) {
    if (ai === -1) return 1;
    if (bi === -1) return -1;
    if (ai !== bi) return ai - bi;
  }
  return a.localeCompare(b, undefined, { sensitivity: 'base' });
}

function compareColour(a: ColourItem, b: ColourItem): number {
  if (a.sort_index !== b.sort_index) return a.sort_index - b.sort_index;
  return a.name.localeCompare(b.name, undefined, { sensitivity: 'base' });
}

export function buildColourCatalogTree(
  colours: ColourItem[],
  materials: MaterialItem[] = [],
  coatings: CoatingItem[] = []
): ColourCatalogTree {
  const materialName = new Map(materials.map((m) => [m.id, m.name]));
  const coatingName = new Map(coatings.map((c) => [c.id, c.name]));

  const leafMap = new Map<string, ColourCatalogLeaf>();

  for (const colour of colours) {
    const supplier = norm(colour.supplier, 'Unspecified supplier');
    const collection = norm(colour.collection, 'General');
    const coatingId = colour.coating_id || '__none__';
    const materialId = colour.material_id || '__none__';
    const key = `${supplier}::${collection}::${coatingId}::${materialId}`;

    let leaf = leafMap.get(key);
    if (!leaf) {
      leaf = {
        supplier,
        collection,
        coatingId,
        coatingName:
          coatingId === '__none__'
            ? 'No coating'
            : coatingName.get(coatingId) || 'Unknown coating',
        materialId,
        materialName:
          materialId === '__none__'
            ? 'No material'
            : materialName.get(materialId) || 'Unknown material',
        colours: [],
      };
      leafMap.set(key, leaf);
    }
    leaf.colours.push(colour);
  }

  const leaves = Array.from(leafMap.values()).map((leaf) => ({
    ...leaf,
    colours: [...leaf.colours].sort(compareColour),
  }));

  leaves.sort((a, b) => {
    const s = compareLabel(a.supplier, b.supplier);
    if (s) return s;
    const c = compareLabel(a.collection, b.collection, COLLECTION_ORDER);
    if (c) return c;
    const co = compareLabel(a.coatingName, b.coatingName);
    if (co) return co;
    return compareLabel(a.materialName, b.materialName);
  });

  type MatNode = { key: string; label: string; colours: ColourItem[] };
  type CoatNode = { key: string; label: string; materials: Map<string, MatNode> };
  type CollNode = { key: string; label: string; coatings: Map<string, CoatNode> };
  type SupNode = { key: string; label: string; collections: Map<string, CollNode> };

  const suppliers = new Map<string, SupNode>();

  for (const leaf of leaves) {
    let sup = suppliers.get(leaf.supplier);
    if (!sup) {
      sup = { key: leaf.supplier, label: leaf.supplier, collections: new Map() };
      suppliers.set(leaf.supplier, sup);
    }
    let coll = sup.collections.get(leaf.collection);
    if (!coll) {
      coll = { key: leaf.collection, label: leaf.collection, coatings: new Map() };
      sup.collections.set(leaf.collection, coll);
    }
    let coat = coll.coatings.get(leaf.coatingId);
    if (!coat) {
      coat = { key: leaf.coatingId, label: leaf.coatingName, materials: new Map() };
      coll.coatings.set(leaf.coatingId, coat);
    }
    let mat = coat.materials.get(leaf.materialId);
    if (!mat) {
      mat = { key: leaf.materialId, label: leaf.materialName, colours: [] };
      coat.materials.set(leaf.materialId, mat);
    }
    mat.colours.push(...leaf.colours);
  }

  return {
    leaves,
    suppliers: Array.from(suppliers.values())
      .sort((a, b) => compareLabel(a.label, b.label))
      .map((sup) => ({
        key: sup.key,
        label: sup.label,
        collections: Array.from(sup.collections.values())
          .sort((a, b) => compareLabel(a.label, b.label, COLLECTION_ORDER))
          .map((coll) => ({
            key: coll.key,
            label: coll.label,
            coatings: Array.from(coll.coatings.values())
              .sort((a, b) => compareLabel(a.label, b.label))
              .map((coat) => ({
                key: coat.key,
                label: coat.label,
                materials: Array.from(coat.materials.values())
                  .sort((a, b) => compareLabel(a.label, b.label))
                  .map((mat) => ({
                    key: mat.key,
                    label: mat.label,
                    colours: [...mat.colours].sort(compareColour),
                  })),
              })),
          })),
      })),
  };
}

export function filterColoursForCatalogSearch(
  colours: ColourItem[],
  query: string,
  materials: MaterialItem[] = [],
  coatings: CoatingItem[] = []
): ColourItem[] {
  const q = query.trim().toLowerCase();
  if (!q) return colours;
  const materialName = new Map(materials.map((m) => [m.id, m.name]));
  const coatingName = new Map(coatings.map((c) => [c.id, c.name]));
  return colours.filter((c) => {
    const hay = [
      c.name,
      c.collection,
      c.supplier,
      c.import_key,
      c.sri_value,
      c.finish_note,
      c.material_id ? materialName.get(c.material_id) : '',
      c.coating_id ? coatingName.get(c.coating_id) : '',
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
    return hay.includes(q);
  });
}

export function pathFromColour(colour: ColourItem): ColourCatalogPath {
  return {
    supplier: norm(colour.supplier, 'Unspecified supplier'),
    collection: norm(colour.collection, 'General'),
    coatingId: colour.coating_id || '__none__',
    materialId: colour.material_id || '__none__',
  };
}

export function uniqueSortedLabels(values: Array<string | null | undefined>): string[] {
  const set = new Set<string>();
  for (const v of values) {
    const t = (v || '').trim();
    if (t) set.add(t);
  }
  return Array.from(set).sort((a, b) => compareLabel(a, b, COLLECTION_ORDER));
}
