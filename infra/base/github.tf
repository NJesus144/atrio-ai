# Login do GitHub na AWS sem chave fixa. São duas roles:
#   plano:   lê a conta e calcula a mudança. Só a partir da branch main.
#   aplicar: executa a mudança. Só depois da aprovação no ambiente "aws".
# Pull requests não recebem acesso à AWS, porque o repositório é público.

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

locals {
  quem_assume = {
    plano   = "repo:${var.github_repo}:ref:refs/heads/main"
    aplicar = "repo:${var.github_repo}:environment:aws"
  }
}

data "aws_iam_policy_document" "confianca" {
  for_each = local.quem_assume

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = [each.value]
    }
  }
}

resource "aws_iam_role" "github" {
  for_each = local.quem_assume

  name                 = "atrio-base-${each.key}"
  assume_role_policy   = data.aws_iam_policy_document.confianca[each.key].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "github" {
  for_each = {
    plano   = data.aws_iam_policy_document.plano.json
    aplicar = data.aws_iam_policy_document.aplicar.json
  }

  name   = each.key
  role   = aws_iam_role.github[each.key].id
  policy = each.value
}
