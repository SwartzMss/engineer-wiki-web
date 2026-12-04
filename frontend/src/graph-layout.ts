import type { GraphResponse } from './types';

export const GRAPH_NODE_WIDTH = 216;
export const GRAPH_NODE_HEIGHT = 72;

export interface GraphPoint {
  x: number;
  y: number;
}

export interface GraphNodeMetrics {
  incomingLinks: number;
  outgoingLinks: number;
  incomingRelations: number;
  outgoingRelations: number;
  degree: number;
}

export interface GraphVisualEdge {
  id: string;
  sourcePageId: string;
  targetPageId: string;
  count: number;
  linkTexts: string[];
  path: string;
}

export interface GraphLayout {
  width: number;
  height: number;
  positions: Map<string, GraphPoint>;
  metrics: Map<string, GraphNodeMetrics>;
  edges: GraphVisualEdge[];
  relatedNodeIds: Set<string>;
  relationCount: number;
  linkCount: number;
}

interface EdgeGroup {
  sourcePageId: string;
  targetPageId: string;
  count: number;
  linkTexts: string[];
}

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

function stableHash(value: string): number {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function edgeKey(source: string, target: string): string {
  return source + '\u0000' + target;
}

function format(value: number): string {
  return String(Math.round(value * 10) / 10);
}

function createEdgePath(
  source: GraphPoint,
  target: GraphPoint,
  sourcePageId: string,
  targetPageId: string,
  hasReverse: boolean,
): string {
  if (sourcePageId === targetPageId) {
    const right = source.x + GRAPH_NODE_WIDTH / 2 - 12;
    return 'M ' + format(right) + ' ' + format(source.y - 18)
      + ' C ' + format(right + 105) + ' ' + format(source.y - 105)
      + ' ' + format(right + 105) + ' ' + format(source.y + 105)
      + ' ' + format(right) + ' ' + format(source.y + 18);
  }

  const dx = target.x - source.x;
  const dy = target.y - source.y;
  const distance = Math.max(1, Math.hypot(dx, dy));
  const horizontalScale = (GRAPH_NODE_WIDTH / 2) / Math.max(0.001, Math.abs(dx));
  const verticalScale = (GRAPH_NODE_HEIGHT / 2) / Math.max(0.001, Math.abs(dy));
  const scale = Math.min(horizontalScale, verticalScale);
  const startX = source.x + dx * scale;
  const startY = source.y + dy * scale;
  const endX = target.x - dx * scale;
  const endY = target.y - dy * scale;
  // Reversing the edge also reverses its normal vector, so use the same
  // positive offset to keep reciprocal links on opposite sides of the chord.
  const curveOffset = hasReverse ? 26 : 0;
  const controlX = (startX + endX) / 2 - (dy / distance) * curveOffset;
  const controlY = (startY + endY) / 2 + (dx / distance) * curveOffset;

  return 'M ' + format(startX) + ' ' + format(startY)
    + ' Q ' + format(controlX) + ' ' + format(controlY)
    + ' ' + format(endX) + ' ' + format(endY);
}

export function buildGraphLayout(
  graph: GraphResponse,
  selectedPageId: string | null = null,
): GraphLayout | null {
  const nodes = graph.nodes;
  const count = nodes.length;
  if (count === 0) return null;

  const nodeIds = new Set(nodes.map((node) => node.page_id));
  const edgeGroups = new Map<string, EdgeGroup>();
  for (const edge of graph.edges) {
    if (!nodeIds.has(edge.source_page_id) || !nodeIds.has(edge.target_page_id)) continue;
    const key = edgeKey(edge.source_page_id, edge.target_page_id);
    const existing = edgeGroups.get(key);
    if (existing) {
      existing.count += 1;
      const label = edge.link_text.trim();
      if (label && !existing.linkTexts.includes(label) && existing.linkTexts.length < 3) {
        existing.linkTexts.push(label);
      }
    } else {
      edgeGroups.set(key, {
        sourcePageId: edge.source_page_id,
        targetPageId: edge.target_page_id,
        count: 1,
        linkTexts: edge.link_text.trim() ? [edge.link_text.trim()] : [],
      });
    }
  }

  const metrics = new Map<string, GraphNodeMetrics>();
  const adjacency = new Map<string, Set<string>>();
  for (const node of nodes) {
    metrics.set(node.page_id, {
      incomingLinks: 0,
      outgoingLinks: 0,
      incomingRelations: 0,
      outgoingRelations: 0,
      degree: 0,
    });
    adjacency.set(node.page_id, new Set());
  }

  for (const edge of edgeGroups.values()) {
    const sourceMetrics = metrics.get(edge.sourcePageId);
    const targetMetrics = metrics.get(edge.targetPageId);
    if (!sourceMetrics || !targetMetrics) continue;
    sourceMetrics.outgoingLinks += edge.count;
    sourceMetrics.outgoingRelations += 1;
    targetMetrics.incomingLinks += edge.count;
    targetMetrics.incomingRelations += 1;
    if (edge.sourcePageId !== edge.targetPageId) {
      adjacency.get(edge.sourcePageId)?.add(edge.targetPageId);
      adjacency.get(edge.targetPageId)?.add(edge.sourcePageId);
    }
  }

  for (const [pageId, value] of metrics) {
    value.degree = adjacency.get(pageId)?.size ?? 0;
  }

  const selectedExists = selectedPageId !== null && nodeIds.has(selectedPageId);
  const rootId = selectedPageId !== null && nodeIds.has(selectedPageId)
    ? selectedPageId
    : [...nodes].sort((left, right) => {
      const degreeDifference = (metrics.get(right.page_id)?.degree ?? 0)
        - (metrics.get(left.page_id)?.degree ?? 0);
      return degreeDifference || left.page_id.localeCompare(right.page_id);
    })[0].page_id;

  const distances = new Map<string, number>([[rootId, 0]]);
  const queue = [rootId];
  for (let cursor = 0; cursor < queue.length; cursor += 1) {
    const current = queue[cursor];
    const nextDistance = (distances.get(current) ?? 0) + 1;
    const neighbors = [...(adjacency.get(current) ?? [])].sort();
    for (const neighbor of neighbors) {
      if (distances.has(neighbor)) continue;
      distances.set(neighbor, nextDistance);
      queue.push(neighbor);
    }
  }

  const width = Math.max(1200, Math.ceil(Math.sqrt(count) * 200));
  const height = Math.max(820, Math.ceil(Math.sqrt(count) * 150));
  const centerX = width / 2;
  const centerY = height / 2;
  const minDimension = Math.min(width, height);
  const positions = new Map<string, GraphPoint>([[rootId, { x: centerX, y: centerY }]]);
  const orderedNodes = [...nodes].filter((node) => node.page_id !== rootId).sort((left, right) => {
    const leftDistance = distances.get(left.page_id) ?? Number.MAX_SAFE_INTEGER;
    const rightDistance = distances.get(right.page_id) ?? Number.MAX_SAFE_INTEGER;
    const distanceDifference = leftDistance - rightDistance;
    const degreeDifference = (metrics.get(right.page_id)?.degree ?? 0)
      - (metrics.get(left.page_id)?.degree ?? 0);
    return distanceDifference || degreeDifference || left.page_id.localeCompare(right.page_id);
  });

  orderedNodes.forEach((node, index) => {
    const distance = distances.get(node.page_id);
    const radius = distance === undefined
      ? minDimension * 0.39
      : Math.min(minDimension * 0.43, 155 + Math.max(0, distance - 1) * 112);
    const angle = index * GOLDEN_ANGLE + (stableHash(node.page_id) % 360) * Math.PI / 180;
    positions.set(node.page_id, {
      x: centerX + Math.cos(angle) * radius,
      y: centerY + Math.sin(angle) * radius,
    });
  });

  const nodeIndex = new Map<string, number>();
  nodes.forEach((node, index) => nodeIndex.set(node.page_id, index));
  const points = nodes.map((node) => positions.get(node.page_id) ?? { x: centerX, y: centerY });
  const displacementX = new Array<number>(count).fill(0);
  const displacementY = new Array<number>(count).fill(0);
  const idealDistance = Math.max(230, Math.min(320, Math.sqrt((width * height) / count) * 0.7));
  const iterations = 140;

  for (let iteration = 0; iteration < iterations; iteration += 1) {
    displacementX.fill(0);
    displacementY.fill(0);

    for (let left = 0; left < count; left += 1) {
      for (let right = left + 1; right < count; right += 1) {
        let dx = points[left].x - points[right].x;
        let dy = points[left].y - points[right].y;
        let distance = Math.hypot(dx, dy);
        if (distance < 0.01) {
          dx = 0.01 * (left + 1);
          dy = 0.01 * (right + 1);
          distance = Math.hypot(dx, dy);
        }
        const force = (idealDistance * idealDistance) / distance;
        const fx = (dx / distance) * force;
        const fy = (dy / distance) * force;
        displacementX[left] += fx;
        displacementY[left] += fy;
        displacementX[right] -= fx;
        displacementY[right] -= fy;
      }
    }

    for (const edge of edgeGroups.values()) {
      if (edge.sourcePageId === edge.targetPageId) continue;
      const sourceIndex = nodeIndex.get(edge.sourcePageId);
      const targetIndex = nodeIndex.get(edge.targetPageId);
      if (sourceIndex === undefined || targetIndex === undefined) continue;
      const dx = points[targetIndex].x - points[sourceIndex].x;
      const dy = points[targetIndex].y - points[sourceIndex].y;
      const distance = Math.max(0.01, Math.hypot(dx, dy));
      const weight = 0.72 * (1 + Math.log2(edge.count));
      const force = (distance * distance / idealDistance) * weight;
      const fx = (dx / distance) * force;
      const fy = (dy / distance) * force;
      displacementX[sourceIndex] += fx;
      displacementY[sourceIndex] += fy;
      displacementX[targetIndex] -= fx;
      displacementY[targetIndex] -= fy;
    }

    const temperature = 92 * (1 - iteration / iterations);
    for (let index = 0; index < count; index += 1) {
      if (nodes[index].page_id === rootId) continue;
      displacementX[index] += (centerX - points[index].x) * 0.012;
      displacementY[index] += (centerY - points[index].y) * 0.012;
      const length = Math.hypot(displacementX[index], displacementY[index]);
      if (length < 0.001) continue;
      const step = Math.min(length, temperature);
      points[index].x += (displacementX[index] / length) * step;
      points[index].y += (displacementY[index] / length) * step;
      points[index].x = Math.max(GRAPH_NODE_WIDTH / 2 + 48,
        Math.min(width - GRAPH_NODE_WIDTH / 2 - 48, points[index].x));
      points[index].y = Math.max(GRAPH_NODE_HEIGHT / 2 + 48,
        Math.min(height - GRAPH_NODE_HEIGHT / 2 - 48, points[index].y));
    }
  }

  nodes.forEach((node, index) => positions.set(node.page_id, points[index]));

  const relatedNodeIds = new Set<string>();
  if (selectedExists && selectedPageId) {
    relatedNodeIds.add(selectedPageId);
    for (const edge of edgeGroups.values()) {
      if (edge.sourcePageId === selectedPageId) relatedNodeIds.add(edge.targetPageId);
      if (edge.targetPageId === selectedPageId) relatedNodeIds.add(edge.sourcePageId);
    }
  } else {
    for (const node of nodes) relatedNodeIds.add(node.page_id);
  }

  const visualEdges: GraphVisualEdge[] = [...edgeGroups.values()]
    .sort((left, right) => left.sourcePageId.localeCompare(right.sourcePageId)
      || left.targetPageId.localeCompare(right.targetPageId))
    .map((edge) => {
      const source = positions.get(edge.sourcePageId);
      const target = positions.get(edge.targetPageId);
      const reverseExists = edgeGroups.has(edgeKey(edge.targetPageId, edge.sourcePageId));
      return {
        id: edgeKey(edge.sourcePageId, edge.targetPageId),
        sourcePageId: edge.sourcePageId,
        targetPageId: edge.targetPageId,
        count: edge.count,
        linkTexts: edge.linkTexts,
        path: source && target
          ? createEdgePath(source, target, edge.sourcePageId, edge.targetPageId, reverseExists)
          : '',
      };
    });

  return {
    width,
    height,
    positions,
    metrics,
    edges: visualEdges,
    relatedNodeIds,
    relationCount: edgeGroups.size,
    linkCount: graph.edges.length,
  };
}



export const UNIFIED_GRAPH_NODE_WIDTH = 240;
export const UNIFIED_GRAPH_NODE_HEIGHT = 82;

export interface UnifiedGraphNode {
  id: string;
  node_type: 'page' | 'claim' | 'evidence' | 'revision' | 'source';
  label: string;
  subtitle: string;
}

export interface UnifiedGraphEdge {
  id: string;
  source_id: string;
  target_id: string;
  relation_type: string;
  label: string;
}

export interface UnifiedGraphMetrics {
  incoming: number;
  outgoing: number;
  degree: number;
}

export interface UnifiedGraphVisualEdge {
  id: string;
  sourceId: string;
  targetId: string;
  relationType: string;
  label: string;
  path: string;
}

export interface UnifiedGraphLayout {
  width: number;
  height: number;
  positions: Map<string, GraphPoint>;
  metrics: Map<string, UnifiedGraphMetrics>;
  edges: UnifiedGraphVisualEdge[];
  relatedNodeIds: Set<string>;
}

function unifiedEdgeKey(source: string, target: string, relation: string): string {
  return source + '\u0000' + target + '\u0000' + relation;
}

function createUnifiedEdgePath(
  source: GraphPoint,
  target: GraphPoint,
  sourceId: string,
  targetId: string,
  hasReverse: boolean,
  relationType: string,
): string {
  if (sourceId === targetId) {
    const right = source.x + UNIFIED_GRAPH_NODE_WIDTH / 2 - 12;
    return 'M ' + format(right) + ' ' + format(source.y - 18)
      + ' C ' + format(right + 105) + ' ' + format(source.y - 105)
      + ' ' + format(right + 105) + ' ' + format(source.y + 105)
      + ' ' + format(right) + ' ' + format(source.y + 18);
  }
  const dx = target.x - source.x;
  const dy = target.y - source.y;
  if (Math.abs(dx) < 20 && sourceId !== targetId) {
    const startX = source.x + UNIFIED_GRAPH_NODE_WIDTH / 2 - 8;
    const endX = target.x + UNIFIED_GRAPH_NODE_WIDTH / 2 - 8;
    const sideX = Math.max(startX, endX) + 90 + (hasReverse ? 28 : 0);
    const bend = Math.max(40, Math.abs(dy) * 0.35);
    return 'M ' + format(startX) + ' ' + format(source.y)
      + ' C ' + format(sideX) + ' ' + format(source.y + Math.sign(dy || 1) * bend)
      + ' ' + format(sideX) + ' ' + format(target.y - Math.sign(dy || 1) * bend)
      + ' ' + format(endX) + ' ' + format(target.y);
  }
  const distance = Math.max(1, Math.hypot(dx, dy));
  const horizontalScale = (UNIFIED_GRAPH_NODE_WIDTH / 2) / Math.max(0.001, Math.abs(dx));
  const verticalScale = (UNIFIED_GRAPH_NODE_HEIGHT / 2) / Math.max(0.001, Math.abs(dy));
  const scale = Math.min(horizontalScale, verticalScale);
  const startX = source.x + dx * scale;
  const startY = source.y + dy * scale;
  const endX = target.x - dx * scale;
  const endY = target.y - dy * scale;
  const relationOffset = (stableHash(relationType) % 3 - 1) * 13;
  const curveOffset = (hasReverse ? 30 : 0) + relationOffset;
  const controlX = (startX + endX) / 2 - (dy / distance) * curveOffset;
  const controlY = (startY + endY) / 2 + (dx / distance) * curveOffset;
  return 'M ' + format(startX) + ' ' + format(startY)
    + ' Q ' + format(controlX) + ' ' + format(controlY)
    + ' ' + format(endX) + ' ' + format(endY);
}

export function buildUnifiedGraphLayout(
  nodes: UnifiedGraphNode[],
  edges: UnifiedGraphEdge[],
  selectedNodeId: string | null = null,
): UnifiedGraphLayout | null {
  if (nodes.length === 0) return null;
  const nodeIds = new Set(nodes.map((node) => node.id));
  const edgeGroups = new Map<string, UnifiedGraphEdge>();
  for (const edge of edges) {
    if (!nodeIds.has(edge.source_id) || !nodeIds.has(edge.target_id)) continue;
    edgeGroups.set(
      unifiedEdgeKey(edge.source_id, edge.target_id, edge.relation_type),
      edge,
    );
  }

  const metrics = new Map<string, UnifiedGraphMetrics>();
  const adjacency = new Map<string, Set<string>>();
  for (const node of nodes) {
    metrics.set(node.id, { incoming: 0, outgoing: 0, degree: 0 });
    adjacency.set(node.id, new Set());
  }
  for (const edge of edgeGroups.values()) {
    const source = metrics.get(edge.source_id);
    const target = metrics.get(edge.target_id);
    if (!source || !target) continue;
    source.outgoing += 1;
    target.incoming += 1;
    if (edge.source_id !== edge.target_id) {
      adjacency.get(edge.source_id)?.add(edge.target_id);
      adjacency.get(edge.target_id)?.add(edge.source_id);
    }
  }
  for (const [id, value] of metrics) {
    value.degree = adjacency.get(id)?.size ?? 0;
  }

  const selectedExists = selectedNodeId !== null && nodeIds.has(selectedNodeId);
  const rootId = selectedExists && selectedNodeId
    ? selectedNodeId
    : [...nodes].sort((left, right) => {
      const pageBias = Number(right.node_type === 'page') - Number(left.node_type === 'page');
      const degreeDifference = (metrics.get(right.id)?.degree ?? 0)
        - (metrics.get(left.id)?.degree ?? 0);
      return pageBias || degreeDifference || left.id.localeCompare(right.id);
    })[0].id;

  const distances = new Map<string, number>([[rootId, 0]]);
  const queue = [rootId];
  for (let cursor = 0; cursor < queue.length; cursor += 1) {
    const current = queue[cursor];
    const nextDistance = (distances.get(current) ?? 0) + 1;
    const neighbors = [...(adjacency.get(current) ?? [])].sort();
    for (const neighbor of neighbors) {
      if (distances.has(neighbor)) continue;
      distances.set(neighbor, nextDistance);
      queue.push(neighbor);
    }
  }

  const count = nodes.length;
  const width = Math.max(1500, Math.ceil(Math.sqrt(count) * 260));
  const height = Math.max(900, Math.ceil(Math.sqrt(count) * 210));
  const centerX = width / 2;
  const centerY = height / 2;
  const minDimension = Math.min(width, height);
  const positions = new Map<string, GraphPoint>([[rootId, { x: centerX, y: centerY }]]);
  const orderedNodes = [...nodes].filter((node) => node.id !== rootId).sort((left, right) => {
    const leftDistance = distances.get(left.id) ?? Number.MAX_SAFE_INTEGER;
    const rightDistance = distances.get(right.id) ?? Number.MAX_SAFE_INTEGER;
    const distanceDifference = leftDistance - rightDistance;
    const degreeDifference = (metrics.get(right.id)?.degree ?? 0)
      - (metrics.get(left.id)?.degree ?? 0);
    return distanceDifference || degreeDifference || left.id.localeCompare(right.id);
  });

  orderedNodes.forEach((node, index) => {
    const distance = distances.get(node.id);
    const radius = distance === undefined
      ? minDimension * 0.39
      : Math.min(minDimension * 0.43, 165 + Math.max(0, distance - 1) * 115);
    const angle = index * GOLDEN_ANGLE + (stableHash(node.id) % 360) * Math.PI / 180;
    positions.set(node.id, {
      x: centerX + Math.cos(angle) * radius,
      y: centerY + Math.sin(angle) * radius,
    });
  });

  const nodeIndex = new Map<string, number>();
  nodes.forEach((node, index) => nodeIndex.set(node.id, index));
  const points = nodes.map((node) => positions.get(node.id) ?? { x: centerX, y: centerY });
  const displacementX = new Array<number>(count).fill(0);
  const displacementY = new Array<number>(count).fill(0);
  const idealDistance = Math.max(245, Math.min(340, Math.sqrt((width * height) / count) * 0.72));
  const iterations = count > 350 ? 48 : 72;

  for (let iteration = 0; iteration < iterations; iteration += 1) {
    displacementX.fill(0);
    displacementY.fill(0);

    for (let left = 0; left < count; left += 1) {
      for (let right = left + 1; right < count; right += 1) {
        let dx = points[left].x - points[right].x;
        let dy = points[left].y - points[right].y;
        let distance = Math.hypot(dx, dy);
        if (distance < 0.01) {
          dx = 0.01 * (left + 1);
          dy = 0.01 * (right + 1);
          distance = Math.hypot(dx, dy);
        }
        const force = (idealDistance * idealDistance) / distance;
        const fx = (dx / distance) * force;
        const fy = (dy / distance) * force;
        displacementX[left] += fx;
        displacementY[left] += fy;
        displacementX[right] -= fx;
        displacementY[right] -= fy;
      }
    }

    for (const edge of edgeGroups.values()) {
      if (edge.source_id === edge.target_id) continue;
      const sourceIndex = nodeIndex.get(edge.source_id);
      const targetIndex = nodeIndex.get(edge.target_id);
      if (sourceIndex === undefined || targetIndex === undefined) continue;
      const dx = points[targetIndex].x - points[sourceIndex].x;
      const dy = points[targetIndex].y - points[sourceIndex].y;
      const distance = Math.max(0.01, Math.hypot(dx, dy));
      const force = (distance * distance / idealDistance) * 0.78;
      const fx = (dx / distance) * force;
      const fy = (dy / distance) * force;
      displacementX[sourceIndex] += fx;
      displacementY[sourceIndex] += fy;
      displacementX[targetIndex] -= fx;
      displacementY[targetIndex] -= fy;
    }

    const temperature = 90 * (1 - iteration / iterations);
    for (let index = 0; index < count; index += 1) {
      if (nodes[index].id === rootId) continue;
      displacementX[index] += (centerX - points[index].x) * 0.012;
      displacementY[index] += (centerY - points[index].y) * 0.012;
      const length = Math.hypot(displacementX[index], displacementY[index]);
      if (length < 0.001) continue;
      const step = Math.min(length, temperature);
      points[index].x += (displacementX[index] / length) * step;
      points[index].y += (displacementY[index] / length) * step;
      points[index].x = Math.max(UNIFIED_GRAPH_NODE_WIDTH / 2 + 48,
        Math.min(width - UNIFIED_GRAPH_NODE_WIDTH / 2 - 48, points[index].x));
      points[index].y = Math.max(UNIFIED_GRAPH_NODE_HEIGHT / 2 + 48,
        Math.min(height - UNIFIED_GRAPH_NODE_HEIGHT / 2 - 48, points[index].y));
    }
  }

  nodes.forEach((node, index) => positions.set(node.id, points[index]));
  const relatedNodeIds = new Set<string>();
  if (selectedExists && selectedNodeId) {
    relatedNodeIds.add(selectedNodeId);
    for (const neighbor of adjacency.get(selectedNodeId) ?? []) relatedNodeIds.add(neighbor);
  } else {
    for (const node of nodes) relatedNodeIds.add(node.id);
  }

  const directedPairs = new Set(
    [...edgeGroups.values()].map((edge) => edge.source_id + '\u0000' + edge.target_id),
  );
  const visualEdges: UnifiedGraphVisualEdge[] = [...edgeGroups.values()]
    .sort((left, right) => left.source_id.localeCompare(right.source_id)
      || left.target_id.localeCompare(right.target_id)
      || left.relation_type.localeCompare(right.relation_type))
    .map((edge) => {
      const source = positions.get(edge.source_id);
      const target = positions.get(edge.target_id);
      const reverseExists = directedPairs.has(edge.target_id + '\u0000' + edge.source_id);
      return {
        id: edge.id,
        sourceId: edge.source_id,
        targetId: edge.target_id,
        relationType: edge.relation_type,
        label: edge.label,
        path: source && target
          ? createUnifiedEdgePath(
            source, target, edge.source_id, edge.target_id, reverseExists, edge.relation_type,
          )
          : '',
      };
    });

  return { width, height, positions, metrics, edges: visualEdges, relatedNodeIds };
}
