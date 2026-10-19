data "aws_availability_zones" "available" {
  state = "available"
}

data "aws_ami" "amazon_linux_2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-x86_64"]
  }

  filter {
    name   = "architecture"
    values = ["x86_64"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

locals {
  availability_zones = slice(data.aws_availability_zones.available.names, 0, 2)

  compute_nodes = {
    namenode1 = { role = "namenode", az_index = 0 }
    namenode2 = { role = "namenode", az_index = 1 }
    datanode1 = { role = "datanode", az_index = 0 }
    datanode2 = { role = "datanode", az_index = 1 }
    datanode3 = { role = "datanode", az_index = 0 }
    datanode4 = { role = "datanode", az_index = 1 }
    datanode5 = { role = "datanode", az_index = 0 }
    client    = { role = "client", az_index = 1 }
  }

  node_security_group_ids = {
    namenode = aws_security_group.namenode.id
    datanode = aws_security_group.datanode.id
    client   = aws_security_group.client.id
  }
}

resource "aws_vpc" "dfsha" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "${var.project_name}-vpc"
  }
}

resource "aws_internet_gateway" "dfsha" {
  vpc_id = aws_vpc.dfsha.id

  tags = {
    Name = "${var.project_name}-igw"
  }
}

resource "aws_subnet" "compute" {
  count = 2

  vpc_id                  = aws_vpc.dfsha.id
  cidr_block              = cidrsubnet(var.vpc_cidr, 8, count.index)
  availability_zone       = local.availability_zones[count.index]
  map_public_ip_on_launch = true

  tags = {
    Name = "${var.project_name}-compute-${count.index + 1}"
    Tier = "compute"
  }
}

resource "aws_subnet" "database" {
  count = 2

  vpc_id            = aws_vpc.dfsha.id
  cidr_block        = cidrsubnet(var.vpc_cidr, 8, count.index + 10)
  availability_zone = local.availability_zones[count.index]

  tags = {
    Name = "${var.project_name}-database-${count.index + 1}"
    Tier = "database"
  }
}

resource "aws_route_table" "compute" {
  vpc_id = aws_vpc.dfsha.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.dfsha.id
  }

  tags = {
    Name = "${var.project_name}-compute"
  }
}

resource "aws_route_table_association" "compute" {
  count = 2

  subnet_id      = aws_subnet.compute[count.index].id
  route_table_id = aws_route_table.compute.id
}

resource "aws_db_subnet_group" "dfsha" {
  name       = "${var.project_name}-database"
  subnet_ids = aws_subnet.database[*].id

  tags = {
    Name = "${var.project_name}-database"
  }
}

resource "aws_security_group" "namenode" {
  name        = "${var.project_name}-namenode"
  description = "Private NameNode REST and internal control-plane traffic."
  vpc_id      = aws_vpc.dfsha.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-namenode"
  }
}

resource "aws_security_group" "datanode" {
  name        = "${var.project_name}-datanode"
  description = "Private DataNode gRPC traffic."
  vpc_id      = aws_vpc.dfsha.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-datanode"
  }
}

resource "aws_security_group" "client" {
  name        = "${var.project_name}-client"
  description = "No inbound access; use AWS Systems Manager Session Manager."
  vpc_id      = aws_vpc.dfsha.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-client"
  }
}

resource "aws_security_group_rule" "namenode_rest_from_datanodes" {
  type                     = "ingress"
  description              = "NameNode REST requests from DataNodes."
  security_group_id        = aws_security_group.namenode.id
  source_security_group_id = aws_security_group.datanode.id
  from_port                = 8000
  to_port                  = 8000
  protocol                 = "tcp"
}

resource "aws_security_group_rule" "namenode_rest_from_client" {
  type                     = "ingress"
  description              = "NameNode REST requests from the client EC2."
  security_group_id        = aws_security_group.namenode.id
  source_security_group_id = aws_security_group.client.id
  from_port                = 8000
  to_port                  = 8000
  protocol                 = "tcp"
}

resource "aws_security_group_rule" "namenode_rest_between_peers" {
  type              = "ingress"
  description       = "NameNode REST requests between peers."
  security_group_id = aws_security_group.namenode.id
  self              = true
  from_port         = 8000
  to_port           = 8000
  protocol          = "tcp"
}

resource "aws_security_group_rule" "datanode_grpc_from_namenodes" {
  type                     = "ingress"
  description              = "DataNode gRPC from NameNodes."
  security_group_id        = aws_security_group.datanode.id
  source_security_group_id = aws_security_group.namenode.id
  from_port                = 9001
  to_port                  = 9001
  protocol                 = "tcp"
}

resource "aws_security_group_rule" "datanode_grpc_from_client" {
  type                     = "ingress"
  description              = "DataNode gRPC from the client EC2."
  security_group_id        = aws_security_group.datanode.id
  source_security_group_id = aws_security_group.client.id
  from_port                = 9001
  to_port                  = 9001
  protocol                 = "tcp"
}

resource "aws_security_group_rule" "datanode_grpc_between_peers" {
  type              = "ingress"
  description       = "DataNode gRPC replication traffic between peers."
  security_group_id = aws_security_group.datanode.id
  self              = true
  from_port         = 9001
  to_port           = 9001
  protocol          = "tcp"
}

resource "aws_security_group" "postgres" {
  name        = "${var.project_name}-postgres"
  description = "PostgreSQL is reachable only from NameNodes."
  vpc_id      = aws_vpc.dfsha.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-postgres"
  }
}

resource "aws_security_group_rule" "postgres_from_namenodes" {
  type                     = "ingress"
  description              = "PostgreSQL from NameNodes only."
  security_group_id        = aws_security_group.postgres.id
  source_security_group_id = aws_security_group.namenode.id
  from_port                = 5432
  to_port                  = 5432
  protocol                 = "tcp"
}

resource "aws_db_instance" "dfsha" {
  identifier                 = "${var.project_name}-postgres"
  engine                     = "postgres"
  engine_version             = var.postgres_engine_version == "" ? null : var.postgres_engine_version
  instance_class             = var.postgres_instance_class
  allocated_storage          = 20
  max_allocated_storage      = 100
  storage_type               = "gp3"
  storage_encrypted          = true
  db_name                    = var.postgres_database_name
  username                   = var.postgres_master_username
  password                   = var.postgres_master_password
  port                       = 5432
  multi_az                   = var.postgres_multi_az
  publicly_accessible        = false
  db_subnet_group_name       = aws_db_subnet_group.dfsha.name
  vpc_security_group_ids     = [aws_security_group.postgres.id]
  backup_retention_period    = var.postgres_backup_retention_days
  auto_minor_version_upgrade = true
  deletion_protection        = false
  skip_final_snapshot        = true
  apply_immediately          = false

  tags = {
    Name = "${var.project_name}-postgres"
  }
}

resource "aws_instance" "compute" {
  for_each = local.compute_nodes

  ami                         = data.aws_ami.amazon_linux_2023.id
  instance_type               = each.value.role == "namenode" ? var.namenode_instance_type : each.value.role == "datanode" ? var.datanode_instance_type : var.client_instance_type
  subnet_id                   = aws_subnet.compute[each.value.az_index].id
  vpc_security_group_ids      = [local.node_security_group_ids[each.value.role]]
  iam_instance_profile        = var.instance_profile_name
  associate_public_ip_address = true
  monitoring                  = false

  root_block_device {
    volume_size           = 16
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  user_data = templatefile("${path.module}/templates/bootstrap.sh.tftpl", {
    source_repository = var.source_repository
    source_ref        = var.source_ref
    dockerfile        = each.value.role == "namenode" ? "docker/namenode.Dockerfile" : each.value.role == "datanode" ? "docker/datanode.Dockerfile" : "docker/client.Dockerfile"
    image_tag         = "dfsha/${each.value.role}:academic-demo"
    role              = each.value.role
  })

  user_data_replace_on_change = true

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  tags = {
    Name = "${var.project_name}-${each.key}"
    Role = each.value.role
  }
}

resource "aws_ebs_volume" "datanode" {
  for_each = {
    for node_name, node in local.compute_nodes : node_name => node
    if node.role == "datanode"
  }

  availability_zone = aws_instance.compute[each.key].availability_zone
  size              = var.datanode_volume_size_gib
  type              = "gp3"
  encrypted         = true

  tags = {
    Name = "${var.project_name}-${each.key}-blocks"
    Role = "datanode-storage"
  }
}

resource "aws_volume_attachment" "datanode" {
  for_each = aws_ebs_volume.datanode

  device_name                    = "/dev/sdf"
  volume_id                      = each.value.id
  instance_id                    = aws_instance.compute[each.key].id
  stop_instance_before_detaching = true
}
