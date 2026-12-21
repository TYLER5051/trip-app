# trip_frontend

This template should help get you started developing with Vue 3 in Vite.

## Recommended IDE Setup

[VS Code](https://code.visualstudio.com/) + [Vue (Official)](https://marketplace.visualstudio.com/items?itemName=Vue.volar) (and disable Vetur).

## Recommended Browser Setup

- Chromium-based browsers (Chrome, Edge, Brave, etc.):
  - [Vue.js devtools](https://chromewebstore.google.com/detail/vuejs-devtools/nhdogjmejiglipccpnnnanhbledajbpd)
  - [Turn on Custom Object Formatter in Chrome DevTools](http://bit.ly/object-formatters)
- Firefox:
  - [Vue.js devtools](https://addons.mozilla.org/en-US/firefox/addon/vue-js-devtools/)
  - [Turn on Custom Object Formatter in Firefox DevTools](https://fxdx.dev/firefox-devtools-custom-object-formatters/)

## Customize configuration

See [Vite Configuration Reference](https://vite.dev/config/).

## Project Setup

Requires Node.js `^22.18.0 || >=24.12.0` and npm `>=9.0.0`. After cloning, run this from `trip_frontend` to install the versions in the lockfile:

```sh
npm ci
```

### Compile and Hot-Reload for Development

```sh
npm run dev
```

### Compile and Minify for Production

```sh
npm run build
```

### Run Component Tests with Vitest

From `trip_frontend`, after `npm ci`:

```sh
npm test
```

To rerun tests as files change:

```sh
npm run test:watch
```

Tests live in `tests/` and use Vue Test Utils with jsdom. Vitest reuses the Vue plugin and the `@` alias from the Vite configuration. Import test functions explicitly from `vitest`. No backend or database is required.

### Lint with Oxlint and ESLint

- `npm run lint` applies automatic fixes and may modify files.
- `npm run lint:ci` checks without modifying files.
