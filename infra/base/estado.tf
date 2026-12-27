# Onde o Terraform da pipeline guarda o estado e os planos aprovados.

resource "random_id" "sufixo" {
  byte_length = 4
}

resource "aws_s3_bucket" "estado" {
  bucket = "atrio-base-estado-${random_id.sufixo.hex}"

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_public_access_block" "estado" {
  bucket                  = aws_s3_bucket.estado.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "estado" {
  bucket = aws_s3_bucket.estado.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "estado" {
  bucket = aws_s3_bucket.estado.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "estado" {
  bucket     = aws_s3_bucket.estado.id
  depends_on = [aws_s3_bucket_versioning.estado]

  rule {
    id     = "planos-antigos"
    status = "Enabled"

    filter {
      prefix = "planos/"
    }

    expiration {
      days = 7
    }

    # O bucket guarda versões: sem isto, o plano apagado ficaria mais 90 dias.
    noncurrent_version_expiration {
      noncurrent_days = 1
    }
  }

  rule {
    id     = "versoes-antigas"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 90
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

data "aws_iam_policy_document" "estado_https" {
  statement {
    sid       = "SomenteHTTPS"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.estado.arn, "${aws_s3_bucket.estado.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "estado" {
  bucket     = aws_s3_bucket.estado.id
  policy     = data.aws_iam_policy_document.estado_https.json
  depends_on = [aws_s3_bucket_public_access_block.estado]
}
