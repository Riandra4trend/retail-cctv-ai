export type TAssetFetcher = {
	fetch: (request: Request) => Promise<Response>;
};

export type TEnv = {
	ASSETS: TAssetFetcher;
	API_ORIGIN?: string;
	ENVIRONMENT?: string;
	LOG_LEVEL?: string;
};

export const ROUTE = {
	API_PREFIX: "/api/",
	HEALTH: "/health",
	HEALTH_ASSET: "/health.json",
} as const;

export const ENVIRONMENT = {
	PRODUCTION: "production",
	DEVELOPMENT: "development",
} as const;
