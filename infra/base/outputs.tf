# Copie para Settings > Secrets and variables > Actions no GitHub.
output "AWS_ROLE_PLANO" {
  value = aws_iam_role.github["plano"].arn
}

output "AWS_ROLE_APLICAR" {
  value = aws_iam_role.github["aplicar"].arn
}

output "TF_BUCKET_ESTADO" {
  value = aws_s3_bucket.estado.id
}

output "AWS_LIMITE_APP" {
  value = aws_iam_policy.limite_app.arn
}
