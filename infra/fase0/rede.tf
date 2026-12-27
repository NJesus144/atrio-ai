# Rede sem nenhuma saída: não há gateway de internet, NAT nem endpoint da AWS.
resource "aws_vpc" "isolada" {
  cidr_block = "10.20.0.0/24"

  # Sem isto, consultas de DNS ainda sairiam da rede e poderiam levar dados,
  # porque o firewall da AWS não filtra o DNS interno.
  enable_dns_support = false

  tags = { Name = "atrio-fase0" }
}

resource "aws_subnet" "isolada" {
  vpc_id     = aws_vpc.isolada.id
  cidr_block = "10.20.0.0/26"

  tags = { Name = "atrio-fase0" }

  timeouts {
    delete = "45m"
  }
}

resource "aws_security_group" "isolada" {
  name        = "atrio-fase0-sql"
  description = "Lambda SQL: nenhuma entrada e nenhuma saida"
  vpc_id      = aws_vpc.isolada.id
  ingress     = []
  egress      = []

  # A AWS pode demorar para soltar a rede de uma Lambda apagada.
  timeouts {
    delete = "45m"
  }
}
