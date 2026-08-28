import { Link } from 'react-router-dom'

export default function ForbiddenPage() {
  return (
    <section>
      <h1>غير مصرح</h1>
      <p>دورك الحالي لا يملك صلاحية الوصول لهذه الصفحة (docs/rbac_matrix.md).</p>
      <Link to="/">العودة للرئيسية</Link>
    </section>
  )
}
