import { z } from 'zod'

const envSchema = z.object({
  // Relative by default so a reverse proxy can serve app and API from one origin.
  VITE_API_BASE_URL: z.string().default('/api/v1'),
})

export const env = envSchema.parse(import.meta.env)
