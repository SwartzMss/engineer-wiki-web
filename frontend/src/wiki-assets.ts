function escapesWikiRoot(href: string, currentPath: string): boolean {
  const normalizedHref = href.replace(/\\/g, '/');
  const rawPath = normalizedHref.split(/[?#]/, 1)[0];
  if (!rawPath) return false;
  let depth = rawPath.startsWith('/')
    ? 0
    : currentPath.split('/').slice(0, -1).length;
  for (const segment of rawPath.replace(/^\/+/, '').split('/')) {
    const normalized = segment.replace(/%2e/gi, '.');
    if (normalized === '.') continue;
    if (normalized === '..') {
      if (depth === 0) return true;
      depth -= 1;
    } else if (segment !== '') {
      depth += 1;
    }
  }
  return false;
}

export function resolveWikiAssetUrl(
  src: string | undefined,
  currentPath: string,
  knowledgeBaseId: string,
  pageId: string,
  snapshotId: string,
): string | null {
  if (
    !src
    || src.length > 2048
    || /[\\\u0000-\u001f\u007f]/.test(src)
    || src.startsWith('//')
    || /^[a-z][a-z0-9+.-]*:/i.test(src)
    || escapesWikiRoot(src, currentPath)
  ) {
    return null;
  }

  try {
    const encodedCurrentPath = currentPath.split('/').map(encodeURIComponent).join('/');
    const base = new URL(encodedCurrentPath, 'https://wiki.local/');
    const target = new URL(src, base);
    if (target.origin !== 'https://wiki.local') return null;

    const path = decodeURIComponent(target.pathname.replace(/^\/+/, ''));
    const segments = path.split('/');
    if (
      !path
      || path === currentPath
      || segments.some((segment) => !segment || segment === '.' || segment === '..')
    ) {
      return null;
    }

    const params = new URLSearchParams({
      page_id: pageId,
      path,
      snapshot_id: snapshotId,
      root_relative: 'true',
    });
    return '/api/v1/knowledge-bases/' + encodeURIComponent(knowledgeBaseId)
      + '/assets?' + params.toString();
  } catch {
    return null;
  }
}
