# Printy

Ferramenta de captura de tela para **Fedora / GNOME (Wayland)** com interface estilo **Flameshot**: selecione a área e use a barra de ferramentas flutuante para anotar, copiar, salvar ou gravar vídeo.

## Funcionalidades

- **Interface estilo Flameshot**: ao apertar `Print`, a tela congela e escurece. Arraste para selecionar a área; alças nas 4 pontas e no meio das bordas permitem redimensionar, e arrastar por dentro move a seleção. `Ctrl+A` seleciona a tela inteira.
- **Barra de ferramentas flutuante**: aparece abaixo da seleção por padrão; se não houver espaço, vai para cima; se a seleção ocupa a tela toda, fica dentro dela. Sempre permanece dentro do monitor ativo e, em telas estreitas, quebra em duas linhas.
- **Vários monitores**: o Printy abre no monitor do mouse e uma barra no topo permite trocar de monitor.
- **Ferramentas de anotação (clique de novo na ferramenta para voltar a mover/redimensionar)**:
  - Seta (`A`), Lápis/Mão livre (`P`), Marca-texto (`H`), Linha (`L`), Retângulo (`R`), Círculo/Elipse (`C`), Texto (`T`), Censurar com tarja sólida (`B`) e Numeração automática 1, 2, 3 (`N`).
  - Paleta de cores GNOME + cor personalizada, espessura do traço, tamanho de fonte, preenchimento de formas e Desfazer/Refazer (`Ctrl+Z` / `Ctrl+Y`).
- **Área de transferência Wayland persistente** via `wl-copy` + salvamento rápido (`Ctrl+S`) ou `Salvar como...` (`Ctrl+Shift+S`).
- **Gravação de vídeo MP4** da área selecionada, com som do sistema e microfone opcionais (botão de câmera na barra).
- **Integração com a tecla `Print`** via `printy --setup-shortcut`.

## Como compilar o RPM no Fedora

```bash
chmod +x scripts/build-rpm.sh
./scripts/build-rpm.sh
```

O pacote `.rpm` será gerado em `./dist/printy-1.0.0-1.fc*.noarch.rpm`.

## Instalação e ativação da tecla Print

```bash
sudo dnf install ./dist/printy-1.0.0-1.fc*.noarch.rpm
printy --setup-shortcut
```

Para restaurar a captura padrão do GNOME na tecla `Print`:

```bash
printy --restore-shortcut
```
