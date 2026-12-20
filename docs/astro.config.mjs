import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';

export default defineConfig({
  site: 'https://hugimuni-labs.github.io',
  base: '/brnrd',
  trailingSlash: 'always',
  integrations: [
    starlight({
      title: 'brnrd',
      description: 'Local coding agents, reachable from anywhere, with continuity across runs.',
      favicon: '/bd-favicon-32.png',
      logo: {
        light: './src/assets/bd-mark-header.png',
        dark: './src/assets/bd-mark-header-dark.png',
        alt: '',
      },
      editLink: {
        baseUrl: 'https://github.com/hugimuni-labs/brnrd/edit/main/docs/src/content/docs/',
      },
      social: [
        { icon: 'github', label: 'GitHub', href: 'https://github.com/hugimuni-labs/brnrd' },
      ],
      customCss: ['./src/styles/brnrd.css'],
      head: [
        {
          // Dark is the product's native mode: make it the default for
          // first-time visitors instead of following the OS preference.
          // Runs before Starlight's ThemeProvider reads localStorage; a
          // visitor's explicit choice (once made) is never overridden.
          tag: 'script',
          content:
            "if(!localStorage.getItem('starlight-theme')){localStorage.setItem('starlight-theme','dark');document.documentElement.dataset.theme='dark';}",
        },
      ],
      lastUpdated: true,
      credits: true,
      sidebar: [
        { label: 'Back to brnrd.dev', link: 'https://brnrd.dev/' },
        { label: 'Home', slug: 'index' },
        {
          label: 'Getting started',
          items: [
            { label: '1. Prerequisites', slug: 'getting-started/prerequisites' },
            { label: '2. Install', slug: 'getting-started/install' },
            { label: '3. Connect', slug: 'getting-started/connect' },
            { label: '4. First task', slug: 'getting-started/first-task' },
          ],
        },
        {
          label: 'Concepts',
          items: [
            { label: 'The resident', slug: 'concepts/resident' },
            { label: 'Runs & environments', slug: 'concepts/environments' },
            { label: 'Gates & authorization', slug: 'concepts/gates' },
            { label: 'Layers', slug: 'concepts/layers' },
          ],
        },
        {
          label: 'Guides',
          items: [
            { label: 'Models & quota', slug: 'guides/models' },
            { label: 'Fuel: what keeps brnrd thinking', slug: 'guides/fuel' },
            { label: 'MCP servers: yours, a kit\'s, or the CLI', slug: 'guides/mcp' },
            { label: 'No always-on machine? Use a VPS', slug: 'guides/vps-install' },
            { label: 'A second machine', slug: 'guides/second-machine' },
            { label: 'Your board on your phone', slug: 'guides/reach' },
            { label: 'Troubleshooting', slug: 'guides/troubleshooting' },
            { label: 'Leaving brnrd', slug: 'guides/leaving' },
          ],
        },
        { label: 'Security & privacy', slug: 'security' },
        { label: 'Self-hosting brnrd', slug: 'self-hosting' },
        {
          label: 'Reference',
          items: [{ label: 'CLI', slug: 'reference/cli' }],
        },
      ],
    }),
  ],
});
