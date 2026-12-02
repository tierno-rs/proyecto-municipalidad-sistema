import {defineConfig} from '@playwright/test';
export default defineConfig({
  testDir:'./e2e', workers:1, timeout:120000,
  use:{baseURL:'http://127.0.0.1:8766',headless:true,channel:'msedge',actionTimeout:20000,trace:'retain-on-failure',screenshot:'only-on-failure'},
  reporter:[['list'],['html',{open:'never',outputFolder:'playwright-report'}]],
  expect:{timeout:10000},
});
