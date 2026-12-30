import { expect, type Locator, type Page } from '@playwright/test';

/**
 * Open a Material select combobox within `scope` and click the matching option.
 */
export async function selectMatOption(
  page: Page,
  scope: Locator,
  comboboxName: string | RegExp,
  optionName: string | RegExp,
): Promise<void> {
  await scope.getByRole('combobox', { name: comboboxName }).click();
  await page.getByRole('option', { name: optionName }).click();
}

/**
 * Open the Edit dialog for a table row via its accessible `aria-label` button.
 */
export async function openRowEditDialog(page: Page, row: Locator): Promise<Locator> {
  await row.getByRole('button', { name: /^edit/i }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  return dialog;
}

/**
 * Click a table row's Delete button and accept or dismiss the `window.confirm` prompt.
 */
export async function deleteRow(page: Page, row: Locator, confirm = true): Promise<void> {
  page.once('dialog', (dialog) => (confirm ? dialog.accept() : dialog.dismiss()));
  await row.getByRole('button', { name: /^delete/i }).click();
}
