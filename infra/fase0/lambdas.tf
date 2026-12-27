data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each = toset(["sql", "visita"])

  name              = "/aws/lambda/atrio-fase0-${each.key}"
  retention_in_days = 7
}

resource "aws_iam_role" "lambda" {
  for_each = toset(["sql", "visita"])

  name                 = "atrio-app-fase0-${each.key}"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = var.limite_app_arn
}

# --- Lambda SQL: só registros e a própria rede. Nenhum acesso a dados. ---

data "aws_iam_policy_document" "sql" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda["sql"].arn}:*"]
  }

  # A AWS usa estas permissões para ligar a Lambda à rede.
  statement {
    actions = [
      "ec2:AssignPrivateIpAddresses",
      "ec2:CreateNetworkInterface",
      "ec2:DeleteNetworkInterface",
      "ec2:DescribeNetworkInterfaces",
      "ec2:DescribeSubnets",
      "ec2:UnassignPrivateIpAddresses",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "sql" {
  name   = "sql"
  role   = aws_iam_role.lambda["sql"].id
  policy = data.aws_iam_policy_document.sql.json
}

resource "aws_lambda_function" "sql" {
  function_name    = "atrio-fase0-sql"
  role             = aws_iam_role.lambda["sql"].arn
  runtime          = "python3.13"
  architectures    = ["x86_64"]
  handler          = "app.handler"
  filename         = "${path.module}/pacotes/sql.zip"
  source_code_hash = filebase64sha256("${path.module}/pacotes/sql.zip")
  memory_size      = 1024
  timeout          = 30

  environment {
    variables = { RODADA = "0" }
  }

  vpc_config {
    subnet_ids         = [aws_subnet.isolada.id]
    security_group_ids = [aws_security_group.isolada.id]
  }

  # O teste de demora troca RODADA para forçar inicializações novas.
  lifecycle {
    ignore_changes = [environment]
  }

  depends_on = [aws_iam_role_policy.sql, aws_cloudwatch_log_group.lambda]
}

# --- Lambda de visitas: emite e confere a identidade de cada visita. ---

resource "aws_dynamodb_table" "visitas" {
  name         = "atrio-fase0-visitas"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "expira_em"
    enabled        = true
  }
}

data "aws_iam_policy_document" "visita" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda["visita"].arn}:*"]
  }

  statement {
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query"]
    resources = [aws_dynamodb_table.visitas.arn]
  }
}

resource "aws_iam_role_policy" "visita" {
  name   = "visita"
  role   = aws_iam_role.lambda["visita"].id
  policy = data.aws_iam_policy_document.visita.json
}

resource "aws_lambda_function" "visita" {
  function_name    = "atrio-fase0-visita"
  role             = aws_iam_role.lambda["visita"].arn
  runtime          = "python3.13"
  architectures    = ["x86_64"]
  handler          = "app.handler"
  filename         = "${path.module}/pacotes/visita.zip"
  source_code_hash = filebase64sha256("${path.module}/pacotes/visita.zip")
  memory_size      = 512
  timeout          = 30

  environment {
    variables = { RODADA = "0" }
  }

  lifecycle {
    ignore_changes = [environment]
  }

  depends_on = [aws_iam_role_policy.visita, aws_cloudwatch_log_group.lambda]
}
