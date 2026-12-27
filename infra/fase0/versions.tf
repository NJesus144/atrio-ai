terraform {
  required_version = "~> 1.17"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }

  # O nome do bucket é informado pela pipeline.
  backend "s3" {
    key          = "estado/fase0.tfstate"
    region       = "us-east-2"
    use_lockfile = true
  }
}

provider "aws" {
  region = "us-east-2"

  default_tags {
    tags = {
      Projeto   = "atrio-ai"
      Ambiente  = "fase0"
      ApagarAte = "2027-01-10"
    }
  }
}

variable "limite_app_arn" {
  description = "Limite de permissões criado em infra/base."
  type        = string
  sensitive   = true
}
