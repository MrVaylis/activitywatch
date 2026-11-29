export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export class RequestSupersededError extends Error {
  constructor() {
    super('Request was superseded by a newer request');
    this.name = 'AbortError';
  }
}
