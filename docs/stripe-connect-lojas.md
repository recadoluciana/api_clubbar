# Apple Pay via Stripe Connect por estabelecimento

Em **Titulares financeiros → Estabelecimentos**, o parceiro seleciona **Conectar com a Stripe** na loja. A autorização OAuth da conta Stripe Standard permite escolher uma conta existente ou começar seu cadastro no Stripe. Quando pagamentos, cartão e repasses estiverem liberados, use **Ativar Apple Pay** para registrar ou validar o domínio do checkout na conta conectada.

O Client web apresenta **Apple Pay via Stripe** quando o domínio foi ativado para a loja. Nessa configuração, a Stripe processa o Apple Pay e o provedor já cadastrado para a loja continua processando Pix e cartão comum. O fluxo atende carrinhos de produtos para retirada sem cashback ou campanhas promocionais. A API calcula `application_fee_amount` a partir do total cobrado e de `loja.vrtaxaprod`, arredondando em centavos. A conta Stripe conectada recebe o total menos a comissão do Clubbar e a tarifa da Stripe.

## Configuração por ambiente

- Preencha as variáveis `STRIPE_CONNECT_*` do arquivo `.env.example` no serviço da API. Use a mesma modalidade para as chaves OAuth, da API, publicável e do webhook. Mantenha a assinatura configurada enquanto houver checkouts Stripe pendentes.
- Cadastre no Stripe Connect a URL de redirecionamento `<STRIPE_CONNECT_BASE_URL>/stripe-connect/lojas/callback`. Para a chave OAuth, use escrita em **Connect OAuth**. Para a chave da API, use leitura de **Accounts** na plataforma e escrita em **Payment Intents** e **Payment Method Domains** nas contas conectadas.
- Configure um webhook para eventos de **contas conectadas** em `<STRIPE_CONNECT_BASE_URL>/pagamentos/apple-pay/stripe/webhook`. Inscreva `account.application.deauthorized`, `payment_intent.amount_capturable_updated`, `payment_intent.succeeded` e `payment_intent.canceled`.
- Configure `STRIPE_CONNECT_CLIENT_URL` com a origem HTTPS do Clubbar Client. Use a origem da API para `STRIPE_CONNECT_BASE_URL`. O domínio registrado para Apple Pay é o domínio da API, que serve a página de pagamento.
- Para limitar o piloto a uma loja em produção, preencha `STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO` com o ID do estabelecimento. Deixe `STRIPE_CONNECT_CHECKOUT_CLIENTE_PILOTO` vazio para oferecer o checkout a todos os clientes logados nessa loja. Se preenchido, o campo limita o teste ao cliente informado.

Os estornos das vendas via Stripe são tratados pelo suporte no Stripe nesta versão.
