/** Переход на страницу оплаты (ЮKassa). Вынесен в модуль для тестируемости. */
export function redirectTo(url: string): void {
  window.location.href = url;
}
