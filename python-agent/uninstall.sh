#!/bin/sh
set -eu
[ "$(id -u)" = 0 ] || { echo 'Entre com su - antes de remover o serviço.'; exit 1; }
systemctl disable --now labmonitor-python.service
echo 'Serviço desabilitado. Arquivos e fila local preservados em /opt/ifms-labmonitor-python.'
