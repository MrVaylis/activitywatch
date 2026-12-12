export function downloadFixture(filename: string, content: string | Blob, type: string): void {
  const url = URL.createObjectURL(typeof content === 'string' ? new Blob([content], { type }) : content);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  try {
    document.body.appendChild(link);
    link.click();
  } finally {
    link.remove();
    // Дать браузеру обработать скачивание перед освобождением URL.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
