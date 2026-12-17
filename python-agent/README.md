# IFMS LabMonitor Python V1 • teste em uma estação

Extraia o ZIP completo. Escolha o sistema operacional da máquina.

Windows x64: abra install.bat e confirme a elevação. Inclui Python 3.14.6 assinado,
psutil e pywin32. O instalador reaproveita Python 3.14 x64 compatível ou instala o
runtime incluído. O serviço IFMSLabMonitorPython inicia com o Windows.
Diretório C:\ProgramData\IFMS\LabMonitorPythonV1. Consulte install.log e service.log.
As tarefas do antigo agente PowerShell são paradas e desabilitadas. Arquivos antigos
são preservados sem importar sua credencial ou seu histórico.

Debian 12+ ou Ubuntu 24.04+ com GNOME e systemd: use su -, entre na pasta extraída
e execute sh install.sh. Requer internet para instalar Python nativo, venv e ferramentas
do sistema via apt. Inclui psutil x86_64. Consulte journalctl -u labmonitor-python.
Pare e desabilite serviços anteriores antes de instalar. Não copie data/ em imagens.

Aguarde o cadastro em Solicitações e aprove o PC. A sincronização ocorre no boot
e a cada 20 minutos. Somente ocorrências de aplicativos configurados e mudanças
do papel de parede geram atividade. Inventário depende de pedido no painel.
Os nomes vinculados no Windows podem provocar reinicialização após 60 segundos.

Em Atualizações selecione o sistema, uma versão superior e o PC. O servidor autoriza
o pacote, e o agente confere origem, SHA-256, plataforma, manifesto e versão.
O atualizador substitui os quatro módulos Python, mantém configuração e fila,
e tenta restaurar o código anterior se a nova versão não iniciar. Mudanças futuras
de runtime ou dependências não estão cobertas por esse atualizador.
Para validar, instale 1.0.0 e envie 1.0.1. Verifique versão e resultado no painel.
Não distribua em lote antes de validar o serviço e a atualização em cada sistema.
