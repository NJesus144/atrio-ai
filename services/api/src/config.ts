const environments = ["local", "dev", "prod"] as const;

export type Config = { environment: (typeof environments)[number] };

export function loadConfig(env: Record<string, string | undefined> = process.env): Config {
  const environment = environments.find((name) => name === env.ATRIO_ENVIRONMENT);
  if (!environment) throw new Error(`ATRIO_ENVIRONMENT must be one of: ${environments.join(", ")}`);
  return { environment };
}
