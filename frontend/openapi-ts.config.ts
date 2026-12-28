import { defineConfig } from '@hey-api/openapi-ts';

export default defineConfig({
  input: './openapi.json',
  output: 'src/app/core/api',
  plugins: [
    '@hey-api/typescript',
    '@hey-api/client-angular',
    '@hey-api/sdk',
    {
      name: '@angular/common',
      httpRequests: true,
      httpResources: true,
    },
  ],
});
