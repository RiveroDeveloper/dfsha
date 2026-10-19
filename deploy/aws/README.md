# Despliegue académico en AWS con Terraform

Esta infraestructura traduce la arquitectura DFSha a recursos de AWS:

- dos NameNodes en EC2;
- cinco DataNodes en EC2, cada uno con un volumen EBS cifrado independiente;
- un cliente en EC2, accesible mediante AWS Systems Manager Session Manager;
- una instancia RDS privada para PostgreSQL;
- una VPC con subredes de cómputo en dos zonas de disponibilidad y subredes
  aisladas para la base de datos.

RDS Multi-AZ es configurable, pero viene desactivado para limitar el costo de
la demo académica. Los dos NameNodes usan el endpoint escritor de RDS. El
proyecto todavía no implementa TLS para REST ni gRPC: esto es una
**infraestructura académica restringida, no apta para producción**. No abras
los puertos de NameNode o DataNode a Internet.

## Requisitos de AWS Academy

Instala Terraform 1.6 o posterior, AWS CLI v2 y el Session Manager Plugin.
Configura las credenciales temporales de AWS Academy y confirma que siguen
vigentes:

```sh
aws sts get-caller-identity
```

Debe existir un instance profile de EC2 que permita Systems Manager mediante
`AmazonSSMManagedInstanceCore`. AWS Academy suele restringir la creación de
roles y políticas IAM; por eso Terraform reutiliza un perfil existente. Pide al
instructor el nombre del perfil que se puede asignar a EC2. Si el laboratorio
no permite SSM, este despliegue no podrá usar el acceso sin SSH configurado
aquí.

El rol de AWS Academy también debe permitir operaciones de VPC, subredes,
rutas, grupos de seguridad, EC2, EBS, RDS e `iam:PassRole`. Los laboratorios
pueden restringir regiones, tipos de instancia, clases RDS o Multi-AZ; ajusta
las variables a lo permitido por tu cuenta.

## Configurar y desplegar

Desde este directorio, crea un archivo local de variables. Define el instance
profile de SSM existente y una contraseña RDS nueva que no uses en otro sitio.
No subas `terraform.tfvars` ni el estado de Terraform al repositorio:

```sh
cp terraform.tfvars.example terraform.tfvars
```

En PowerShell, el equivalente es:

```powershell
Copy-Item terraform.tfvars.example terraform.tfvars
```

Edita `terraform.tfvars` y ejecuta:

```sh
terraform fmt -check -recursive
terraform init
terraform validate
terraform plan -out=dfsha.tfplan
terraform apply dfsha.tfplan
```

Terraform marca la contraseña RDS como sensible en la salida de la CLI, pero
el estado del proveedor AWS sí la contiene. Mantén privados los archivos de
estado y de plan. Para un despliegue compartido o de larga duración, configura
antes un backend remoto cifrado y con acceso restringido.

El bootstrap de EC2 instala Docker, descarga `source_ref` del repositorio
público y construye la imagen correspondiente a cada nodo. **No inicia los
contenedores de la aplicación ni inyecta secretos.** Así no se guardan las
claves JWT, de nodo, de bloques, la contraseña de administrador ni las
credenciales de base de datos en los datos de usuario de EC2. Consulta la
sección de configuración antes de arrancar los servicios.

## Conectarse y comprobar el bootstrap

El cliente no tiene reglas de entrada en su grupo de seguridad. Ejecuta el
comando de Session Manager que devuelve Terraform:

```sh
terraform output -raw client_ssm_command
```

En cada instancia, revisa el resultado del bootstrap y las imágenes:

```sh
sudo tail -n 100 /var/log/dfsha-bootstrap.log
docker image ls
```

El almacenamiento de DataNode queda montado en `/var/lib/dfsha`; cada volumen
EBS cifrado sobrevive a detener e iniciar la instancia. Terminar el despliegue
elimina esos volúmenes y la base RDS.

Terraform muestra las IP privadas de las EC2 y el endpoint RDS:

```sh
terraform output private_addresses
terraform output -raw postgres_endpoint
```

Usa esas IP privadas desde la VPC. El cliente necesita las dos URL de NameNode.
Cada DataNode debe anunciar su IP privada `IP:9001` para las transferencias de
bloques de otros nodos y del cliente.

## Reglas de red

- No se configura acceso SSH entrante. Las EC2 usan el perfil SSM existente.
- El puerto REST `8000` de NameNode acepta tráfico solo desde los grupos de
  seguridad de NameNode, DataNode y cliente.
- El puerto gRPC `9001` de DataNode acepta tráfico solo desde esos mismos
  grupos.
- El puerto RDS `5432` acepta tráfico únicamente del grupo de NameNode.
- RDS no tiene dirección pública y reside en subredes de base de datos sin una
  ruta a Internet Gateway.
- Las EC2 tienen IPv4 pública únicamente para salida a paquetes, GitHub y SSM;
  sus puertos de servicio no son accesibles desde Internet por los grupos de
  seguridad. En producción, el cómputo debería ir en subredes privadas con
  salida controlada, por ejemplo NAT o VPC endpoints.

## Inicio de la aplicación

Esta es la capa de infraestructura, no una versión de producción lista para
usar. Antes de iniciar las imágenes, aprovisiona de forma segura en los
NameNodes `BLOCK_TOKEN_SECRET`, `NODE_KEY`, `JWT_SECRET`, `ADMIN_USER`,
`ADMIN_PASSWORD` y `POSTGRES_DSN`; en los DataNodes configura `BLOCK_TOKEN_SECRET`,
`NODE_KEY`, `DATANODE_MASTER_KEY` y sus IDs, URL y direcciones individuales.
No pongas esos valores en plantillas Terraform ni en archivos versionados.
Sigue el contrato de configuración de [`.env.example`](../../.env.example) y
la [issue de despliegue](../../docs/issues/09-docker-compose-and-cloud-deploy.md);
inicia cada imagen con un archivo de entorno protegido correctamente.

Una vez que los NameNodes y DataNodes estén configurados e iniciados, el cliente
se puede ejecutar interactivamente desde su EC2:

```sh
docker run --rm -it --network host dfsha/client:academic-demo \
  python -m client.cli --namenodes http://IP_PRIVADA_NN1:8000,http://IP_PRIVADA_NN2:8000 \
  --username demo-admin shell
```

Este comando solo inicia el cliente: por sí mismo no configura ni inicia el
sistema de archivos distribuido.

## Costos y limpieza

Se crean ocho EC2, cinco volúmenes EBS y una instancia RDS. Las IPv4 públicas,
EBS, almacenamiento RDS y copias de seguridad pueden generar cargos aunque la
aplicación esté inactiva. Revisa los precios y el saldo del laboratorio antes
de aplicar.

Cuando termines, guarda cualquier evidencia o dato que necesites y elimina los
recursos:

```sh
terraform destroy
```

RDS no crea snapshot final y Terraform elimina los volúmenes DataNode al
destruir el stack. Haz una copia de seguridad antes de destruirlo si necesitas
conservar algo.
