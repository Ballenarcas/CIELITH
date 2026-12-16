import { Link } from 'react-router-dom'

import { buttonVariants } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { PageHeader } from '@/components/ui/PageHeader'

export function NotFoundPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Page not found"
        description="The page you are looking for does not exist or has moved."
      />
      <Card className="p-6">
        <Link to="/" className={buttonVariants({ variant: 'secondary', size: 'sm' })}>
          Back to overview
        </Link>
      </Card>
    </div>
  )
}
