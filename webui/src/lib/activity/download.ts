export function downloadFixture(filename: string, content: string, type: string): void {
  const url = URL.createObjectURL(new Blob([content], { type }));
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
