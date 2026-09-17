# IFMS LabMonitor Python 3.0.0

Agente conectado ao mesmo Supabase e painel existente. Esta é a primeira
versão candidata à substituição do agente PowerShell, não uma implantação
automática nos laboratórios. Valide primeiro em UM computador de teste.

## Recursos migrados

- Serviço no boot, mesmo sem alguém logado.
- Cadastro autenticado por dispositivo, identificação física/MAC da rede ativa
  e IP local. Máquina nova aguarda autorização; conhecida segue a regra atual.
- Ocorrências de início/fim de processos proibidos, com usuário e sessão.
  Chrome e programas sem regra não geram logs indiscriminados de execução.
- Alteração de papel de parede: registro de fingerprints, sem armazenar imagem.
  Windows: perfil de cada sessão Explorer; Linux: sessão GNOME via D-Bus.
- Inventário solicitado pelo site, sem coleta periódica: Windows HKLM/HKU,
  Debian/Ubuntu dpkg. Não inventaria software de perfis Windows descarregados.
- Fila SQLite persistente, lotes de 100, limite de 10.000 registros e confirmação
  antes de removê-los. Dados ficam protegidos de usuários comuns.
- Atualização Python pelo protocolo remoto existente, somente versão superior,
  armazenamento HTTPS do projeto, SHA-256, manifesto/arquivos permitidos,
  backup, reinício do serviço e restauração em caso de falha.
- Renomeação Windows pelo nome/MAC definido no site; recusa máquinas no domínio
  e agenda reinicialização em 60 segundos. Linux não recebe atribuição de nome
  pelo servidor atual, assim como antes desta migração.

Não inclui as sugestões ainda não aprovadas para implementação: tela de
ocorrência única clicável, decisões de autorizar softwares e bloqueio de apps.
Não captura teclas, telas, senhas ou imagens dos estudantes.

## Windows 64 bits

Extraia o ZIP e execute install.bat; confirme a elevação de administrador.
O pacote inclui instalador oficial Python 3.14.6 com assinatura verificada,
psutil e pywin32. Não exige instalação manual de Python. Reutiliza Python 3.14
compatível instalado para todos os usuários quando disponível.

Instala em C:\ProgramData\IFMS\LabMonitorPython; serviço IFMSLabMonitorPython.
O envio vem HABILITADO; não é necessário editar config.json. O serviço inicia
agora e no boot. Máquina nova pode ficar pendente até aprovação no painel.

Se houver agente antigo no caminho padrão C:\ProgramData\IFMS\LabMonitor,
o instalador para/desabilita suas duas tarefas, importa a credencial e os
eventos pendentes sem trocar seus IDs e mantém TODOS os arquivos antigos.
Falha ao migrar/iniciar reativa as tarefas antigas. Instalação customizada
precisa de parada e migração explícitas: agent.py --migrate-legacy CAMINHO.
O piloto Python anterior é parado/desabilitado, mas seus dados não são
importados automaticamente: nunca foi destinado ao uso em produção.

Uma instalação Python já existente não é sobrescrita. Para atualizá-la,
use pacote remoto Python compatível. Veja install.log e service.log na pasta
instalada; consulte data/state.sqlite3 para last_sync sem expor credenciais.

## Debian 12+/Ubuntu 24.04+, GNOME, sem sudo

```sh
su -
cd /caminho/da/pasta-extraida
sh install.sh
```

Instala Python 3.11+ nativo do sistema e venv por apt, certificados, ferramentas
GNOME e dependências. O pacote inclui psutil Linux x86_64; outros ambientes
podem exigir download da dependência. Requer internet para apt-get.
Serviço labmonitor-python.service, pasta /opt/ifms-labmonitor-python.
Envio ao site HABILITADO e início automático no boot, sem sudo.

Não há migração automática de agentes Linux antigos fora do protocolo
PowerShell. Pare a versão antiga antes de iniciar a nova; preserve seus dados.
Para logs: journalctl -u labmonitor-python.service. sh uninstall.sh desabilita
o serviço, preservando todos os arquivos. Ambientes gráficos diferentes do
GNOME precisam de adaptação/teste específico de papel de parede.

## Atualização e segurança

Pacotes PowerShell NÃO atualizam este agente, e pacotes Python NÃO devem ser
enviados a agentes PowerShell. A primeira migração 2.x -> Python 3.x é manual.
Somente futuras versões Python superiores, com manifesto runtime=python,
podem atualizar remotamente. No Linux, o botão remoto é habilitado somente
para pacotes e máquinas Python 3.x; as versões Linux antigas continuam manuais.
Não execute os agentes antigo e novo conectados ao mesmo tempo.

SHA-256 detecta pacote diferente do publicado, mas NÃO substitui assinatura
independente contra invasão da conta Supabase. allowChecksumOnly=true mantém
a política de hash utilizada no sistema atual. Para desabilitar a atualização
na máquina, configure updates.enabled=false; o controle do site também continua
valendo. Nenhuma chave administrativa é distribuída; apenas a chave pública.

Nunca clone a pasta data/ com Clonezilla: a credencial deve pertencer a um único
hardware. O agente e o servidor conferem a identidade e recusam divergências.
O cadastro conhecido segue hardware/MAC, nunca apenas IP ou nome.

## Validação antes de distribuição

Testes automatizados cobrem protocolo, fila, hardware, papel de parede,
nomes, inventário solicitado e validação de pacotes. Detecção nativa no Windows
é verificada localmente sem instalação em massa. Serviço como SYSTEM,
renomeação/reboot, rollback remoto e Debian/GNOME exigem validação de ponta
a ponta num PC de teste antes de chamar esta versão de produção homologada.

Para consultar apenas identidade: python agent.py --diagnose (não envia).
Para teste offline, faça uma cópia de config.json com enabled=false e rode
python agent.py --config config-offline.json --once --data PASTA-DE-TESTE.
Não use --once com a configuração conectada para testes sem autorização.
