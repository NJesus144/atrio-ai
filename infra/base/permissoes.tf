# O que não está liberado aqui é recusado pela AWS.
# Cada fase do projeto pode precisar de mais serviços. Essa ampliação é feita
# neste arquivo e aplicada por uma pessoa, nunca pela pipeline.

data "aws_caller_identity" "atual" {}

locals {
  conta  = data.aws_caller_identity.atual.account_id
  estado = aws_s3_bucket.estado.arn

  roles_app = "arn:aws:iam::${local.conta}:role/atrio-app-*"
  lambdas   = "arn:aws:lambda:${var.regiao}:${local.conta}:function:atrio-*"
  tabelas   = "arn:aws:dynamodb:${var.regiao}:${local.conta}:table/atrio-*"
  registros = "arn:aws:logs:${var.regiao}:${local.conta}:log-group:/aws/lambda/atrio-*"
  buckets   = "arn:aws:s3:::atrio-app-*"

  # Serviços caros ou fora do plano. Já seriam recusados por falta de
  # liberação; a recusa explícita protege de uma liberação ampla por engano.
  proibidos = [
    "bedrock:CreateProvisionedModelThroughput",
    "ec2:CreateNatGateway",
    "ec2:RequestSpotInstances",
    "ec2:RunInstances",
    "eks:*",
    "elasticloadbalancing:*",
    "es:*",
    "aoss:*",
    "kendra:*",
    "rds:*",
    "redshift:*",
    "sagemaker:*",
    "savingsplans:*",
  ]
}

# Leitura da configuração dos recursos, sem ler o conteúdo guardado neles.
data "aws_iam_policy_document" "leitura" {
  statement {
    sid = "LerConfiguracaoDaConta"
    actions = [
      "dynamodb:DescribeContinuousBackups",
      "dynamodb:DescribeTable",
      "dynamodb:DescribeTimeToLive",
      "dynamodb:ListTables",
      "dynamodb:ListTagsOfResource",
      "ec2:DescribeAvailabilityZones",
      "ec2:DescribeNetworkAcls",
      "ec2:DescribeNetworkInterfaces",
      "ec2:DescribeRouteTables",
      "ec2:DescribeSecurityGroupRules",
      "ec2:DescribeSecurityGroups",
      "ec2:DescribeSubnets",
      "ec2:DescribeTags",
      "ec2:DescribeVpcAttribute",
      "ec2:DescribeVpcs",
      "logs:DescribeLogGroups",
      "logs:ListTagsForResource",
    ]
    resources = ["*"]
  }

  statement {
    sid = "LerLambdas"
    actions = [
      "lambda:GetFunction",
      "lambda:GetFunctionCodeSigningConfig",
      "lambda:GetFunctionConfiguration",
      "lambda:GetFunctionConcurrency",
      "lambda:GetPolicy",
      "lambda:ListTags",
      "lambda:ListVersionsByFunction",
    ]
    resources = [local.lambdas]
  }

  statement {
    sid = "LerRolesDoApp"
    actions = [
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:ListRolePolicies",
      "iam:ListRoleTags",
    ]
    resources = [local.roles_app]
  }

  statement {
    sid = "LerConfiguracaoDosBuckets"
    actions = [
      "s3:GetAccelerateConfiguration",
      "s3:GetBucket*",
      "s3:GetEncryptionConfiguration",
      "s3:GetLifecycleConfiguration",
      "s3:GetReplicationConfiguration",
      "s3:ListBucket",
    ]
    resources = [local.buckets]
  }

  statement {
    sid       = "ListarEstado"
    actions   = ["s3:ListBucket"]
    resources = [local.estado]
  }

  statement {
    sid       = "LerEstado"
    actions   = ["s3:GetObject"]
    resources = ["${local.estado}/estado/*"]
  }
}

data "aws_iam_policy_document" "plano" {
  source_policy_documents = [data.aws_iam_policy_document.leitura.json]

  statement {
    sid       = "GuardarPlano"
    actions   = ["s3:PutObject"]
    resources = ["${local.estado}/planos/*"]
  }
}

data "aws_iam_policy_document" "aplicar" {
  source_policy_documents = [data.aws_iam_policy_document.leitura.json]

  statement {
    sid       = "LerPlanoAprovado"
    actions   = ["s3:GetObject"]
    resources = ["${local.estado}/planos/*"]
  }

  statement {
    sid       = "GravarEstado"
    actions   = ["s3:PutObject"]
    resources = ["${local.estado}/estado/*"]
  }

  statement {
    sid       = "LiberarTravaDoEstado"
    actions   = ["s3:DeleteObject"]
    resources = ["${local.estado}/estado/*.tflock"]
  }

  statement {
    sid = "Lambdas"
    actions = [
      "lambda:CreateFunction",
      "lambda:DeleteFunction",
      "lambda:InvokeFunction",
      "lambda:TagResource",
      "lambda:UntagResource",
      "lambda:UpdateFunctionCode",
      "lambda:UpdateFunctionConfiguration",
    ]
    resources = [local.lambdas]
  }

  statement {
    sid = "Tabelas"
    actions = [
      "dynamodb:CreateTable",
      "dynamodb:DeleteTable",
      "dynamodb:TagResource",
      "dynamodb:UntagResource",
      "dynamodb:UpdateContinuousBackups",
      "dynamodb:UpdateTable",
      "dynamodb:UpdateTimeToLive",
    ]
    resources = [local.tabelas]
  }

  statement {
    sid = "Buckets"
    actions = [
      "s3:CreateBucket",
      "s3:DeleteBucket",
      "s3:DeleteObject",
      "s3:GetObject",
      "s3:GetObjectTagging",
      "s3:PutBucketPublicAccessBlock",
      "s3:PutBucketTagging",
      "s3:PutBucketVersioning",
      "s3:PutEncryptionConfiguration",
      "s3:PutLifecycleConfiguration",
      "s3:PutObject",
      "s3:PutObjectTagging",
    ]
    resources = [local.buckets, "${local.buckets}/*"]
  }

  statement {
    sid = "Registros"
    actions = [
      "logs:CreateLogGroup",
      "logs:DeleteLogGroup",
      "logs:PutRetentionPolicy",
      "logs:TagResource",
      "logs:UntagResource",
    ]
    resources = [local.registros, "${local.registros}:*"]
  }

  statement {
    sid = "CriarRede"
    actions = [
      "ec2:CreateRouteTable",
      "ec2:CreateSecurityGroup",
      "ec2:CreateSubnet",
      "ec2:CreateVpc",
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.regiao]
    }
  }

  statement {
    sid       = "EtiquetarRedeAoCriar"
    actions   = ["ec2:CreateTags"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "ec2:CreateAction"
      values   = ["CreateRouteTable", "CreateSecurityGroup", "CreateSubnet", "CreateVpc"]
    }
  }

  statement {
    sid = "AlterarSomenteARedeDoProjeto"
    actions = [
      "ec2:AssociateRouteTable",
      "ec2:DeleteRouteTable",
      "ec2:DeleteSecurityGroup",
      "ec2:DeleteSubnet",
      "ec2:DeleteVpc",
      "ec2:DisassociateRouteTable",
      "ec2:ModifySubnetAttribute",
      "ec2:ModifyVpcAttribute",
      "ec2:RevokeSecurityGroupEgress",
      "ec2:RevokeSecurityGroupIngress",
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Projeto"
      values   = ["atrio-ai"]
    }
  }

  # A AWS cria a interface de rede da Lambda sem a etiqueta do projeto, então
  # o limite aqui é a conta e a região. A AWS recusa apagar uma interface em uso.
  statement {
    sid       = "ApagarInterfaceDeRedeSolta"
    actions   = ["ec2:DeleteNetworkInterface"]
    resources = ["arn:aws:ec2:${var.regiao}:${local.conta}:network-interface/*"]
  }

  # Toda role criada pela pipeline nasce com o limite abaixo.
  statement {
    sid = "CriarRolesComLimite"
    actions = [
      "iam:CreateRole",
      "iam:DeleteRolePolicy",
      "iam:PutRolePolicy",
    ]
    resources = [local.roles_app]

    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [aws_iam_policy.limite_app.arn]
    }
  }

  statement {
    sid       = "ManterRolesDoApp"
    actions   = ["iam:DeleteRole", "iam:TagRole", "iam:UntagRole"]
    resources = [local.roles_app]
  }

  statement {
    sid       = "EntregarRoleSomenteALambda"
    actions   = ["iam:PassRole"]
    resources = [local.roles_app]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["lambda.amazonaws.com"]
    }
  }

  statement {
    sid       = "NuncaCriar"
    effect    = "Deny"
    actions   = local.proibidos
    resources = ["*"]
  }
}

# Teto das roles do app. Uma Lambda nunca passa disto, mesmo que a política
# dela peça mais. O teto não concede nada sozinho.
data "aws_iam_policy_document" "limite_app" {
  statement {
    sid       = "RegistrosDasLambdas"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.registros}:*"]
  }

  statement {
    sid = "DadosDoApp"
    actions = [
      "dynamodb:DeleteItem",
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:Query",
      "dynamodb:UpdateItem",
      "s3:GetObject",
      "s3:PutObject",
    ]
    resources = [local.tabelas, "${local.buckets}/*"]
  }

  # A AWS exige "*" para as interfaces de rede de uma Lambda em VPC.
  statement {
    sid = "RedeDaLambda"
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

resource "aws_iam_policy" "limite_app" {
  name   = "atrio-base-limite-app"
  policy = data.aws_iam_policy_document.limite_app.json
}
