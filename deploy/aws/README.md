# Demo deployment on AWS with Terraform

This infrastructure maps the DFSha architecture to AWS resources:

- two NameNodes on EC2;
- five DataNodes on EC2, each with its own encrypted EBS volume;
- a client on EC2, reachable through AWS Systems Manager Session Manager;
- a private RDS instance for PostgreSQL;
- a VPC with compute subnets in two availability zones and isolated subnets for
  the database.

RDS Multi-AZ can be enabled, but it is off by default to limit the cost of the
demo. Both NameNodes use the RDS writer endpoint. The project does not implement
TLS for REST or gRPC yet: this is a **restricted demo infrastructure, not
suitable for production**. Do not open the NameNode or DataNode ports to the
Internet.

## Requirements

Install Terraform 1.6 or later, AWS CLI v2 and the Session Manager Plugin. Set up
your AWS credentials and confirm that they are valid:

```sh
aws sts get-caller-identity
```

There must be an EC2 instance profile that allows Systems Manager through
`AmazonSSMManagedInstanceCore`. Lab accounts such as AWS Academy usually restrict
the creation of IAM roles and policies, so Terraform reuses an existing profile.
If the account does not allow SSM, this deployment can not use the SSH-free
access set up here.

The role you use must also allow operations on VPC, subnets, routes, security
groups, EC2, EBS and RDS, and `iam:PassRole`. Lab accounts may restrict regions,
instance types, RDS classes or Multi-AZ; adjust the variables to what your
account allows.

## Configure and deploy

From this directory, create a local variables file. Set the existing SSM instance
profile and a new RDS password that you do not use anywhere else. Never commit
`terraform.tfvars` or the Terraform state:

```sh
cp terraform.tfvars.example terraform.tfvars
```

In PowerShell:

```powershell
Copy-Item terraform.tfvars.example terraform.tfvars
```

Edit `terraform.tfvars` and run:

```sh
terraform fmt -check -recursive
terraform init
terraform validate
terraform plan -out=dfsha.tfplan
terraform apply dfsha.tfplan
```

Terraform marks the RDS password as sensitive in the CLI output, but the state of
the AWS provider does contain it. Keep the state and plan files private. For a
shared or long-lived deployment, first set up an encrypted remote backend with
restricted access.

The EC2 bootstrap installs Docker, downloads `source_ref` from the public
repository and builds the image of each node. **It does not start the application
containers or inject secrets.** That way the JWT, node and block keys, the
administrator password and the database credentials are never stored in the EC2
user data. Read the start-up section before running the services.

## Connect and check the bootstrap

The client has no inbound rules in its security group. Run the Session Manager
command that Terraform returns:

```sh
terraform output -raw client_ssm_command
```

On each instance, check the result of the bootstrap and the images:

```sh
sudo tail -n 100 /var/log/dfsha-bootstrap.log
docker image ls
```

The DataNode storage is mounted at `/var/lib/dfsha`; each encrypted EBS volume
survives stopping and starting the instance. Destroying the deployment deletes
those volumes and the RDS database.

Terraform shows the private IPs of the EC2 instances and the RDS endpoint:

```sh
terraform output private_addresses
terraform output -raw postgres_endpoint
```

Use those private IPs from inside the VPC. The client needs both NameNode URLs.
Each DataNode must advertise its private address `IP:9001` for block transfers
from other nodes and from the client.

## Network rules

- No inbound SSH access. The EC2 instances use the existing SSM profile.
- The NameNode REST port `8000` only accepts traffic from the NameNode, DataNode
  and client security groups.
- The DataNode gRPC port `9001` only accepts traffic from those same groups.
- The RDS port `5432` only accepts traffic from the NameNode group.
- RDS has no public address and lives in database subnets without a route to an
  Internet Gateway.
- The EC2 instances have a public IPv4 only to reach packages, GitHub and SSM;
  the security groups keep their service ports closed to the Internet. In
  production, compute should be in private subnets with controlled egress, for
  example NAT or VPC endpoints.

## Start the application

This is the infrastructure layer, not a production version ready to use. Before
starting the images, provide `BLOCK_TOKEN_SECRET`, `NODE_KEY`, `JWT_SECRET`,
`ADMIN_USER`, `ADMIN_PASSWORD` and `POSTGRES_DSN` securely on the NameNodes; on
the DataNodes set `BLOCK_TOKEN_SECRET`, `NODE_KEY`, `DATANODE_MASTER_KEY` and
their own IDs, URLs and addresses. Do not put those values in Terraform templates
or versioned files. Follow the configuration of
[`.env.example`](../../.env.example) and start each image with a properly
protected environment file.

Once the NameNodes and DataNodes are configured and running, the client can be
used interactively from its EC2 instance:

```sh
docker run --rm -it --network host dfsha/client:demo \
  python -m client.cli --namenodes http://NN1_PRIVATE_IP:8000,http://NN2_PRIVATE_IP:8000 \
  --username demo-admin shell
```

This command only starts the client: it does not configure or start the
distributed file system.

## Costs and clean-up

It creates eight EC2 instances, five EBS volumes and one RDS instance. Public
IPv4 addresses, EBS, RDS storage and backups can be charged even while the
application is idle. Check the prices and your budget before applying.

When you finish, save any data you need and delete the resources:

```sh
terraform destroy
```

RDS takes no final snapshot and Terraform deletes the DataNode volumes with the
stack. Make a backup before destroying it if you need to keep anything.
