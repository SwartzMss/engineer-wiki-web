import { createElement } from 'react';
import ReactMarkdown from 'react-markdown';
import type { Components } from 'react-markdown';
import rehypeSanitize from 'rehype-sanitize';
import remarkGfm from 'remark-gfm';

const chatComponents: Components = {
  a: ({ href, children }) => {
    // Agent text has no reliable base path; citations are separate controls.
    if (!href || !/^(https?:\/\/|mailto:)/i.test(href)) {
      return createElement('span', null, children);
    }
    return createElement('a', { href, target: '_blank', rel: 'noreferrer noopener' }, children);
  },
  img: ({ alt }) => createElement('span', { className: 'wiki-image-placeholder' }, alt || '图片资源暂不可用'),
};

export function SafeMarkdown({ markdown, components = chatComponents }: {
  markdown: string;
  components?: Components;
}) {
  return createElement(ReactMarkdown, {
    remarkPlugins: [remarkGfm],
    rehypePlugins: [rehypeSanitize],
    // Never interpret raw HTML or fetch embedded remote/local images.
    skipHtml: true,
    components,
    children: markdown,
  });
}
