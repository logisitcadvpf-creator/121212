/**
 * Global Loader Helper
 * Maneja el loader global de la aplicación
 */

class LoaderHelpers {
    static loaderElement = null;
    static activeLoaders = 0;

    /**
     * Inicializa el helper obteniendo el elemento del DOM
     */
    static init() {
        if (!this.loaderElement) {
            this.loaderElement = document.getElementById('globalLoader');
        }
    }

    /**
     * Muestra el loader global
     * @param text - Texto opcional a mostrar (por defecto "Cargando")
     */
    static show(text = 'Cargando') {
        this.init();

        if (!this.loaderElement) {
            console.warn('Global loader element not found');
            return;
        }

        this.activeLoaders++;

        // Actualizar texto si se proporciona
        const loaderText = this.loaderElement.querySelector('.loader-text');
        if (loaderText) {
            loaderText.innerHTML = `${text}<span class="dots"></span>`;
        }

        // Bloquear scroll del body
        document.body.classList.add('loader-active');

        // Mostrar loader con animación fade-in
        this.loaderElement.classList.remove('fade-out');
        this.loaderElement.classList.add('fade-in');
        this.loaderElement.style.display = 'flex';
    }

    /**
     * Oculta el loader global
     * Solo oculta cuando no hay más loaders activos
     */
    static hide() {
        this.init();

        if (!this.loaderElement) {
            return;
        }

        this.activeLoaders = Math.max(0, this.activeLoaders - 1);

        // Solo ocultar si no hay más loaders activos
        if (this.activeLoaders === 0) {
            // Remover clase de bloqueo de scroll
            document.body.classList.remove('loader-active');

            // Ocultar loader con animación fade-out
            this.loaderElement.classList.remove('fade-in');
            this.loaderElement.classList.add('fade-out');

            // Esperar a que termine la animación antes de ocultar
            setTimeout(() => {
                if (this.loaderElement && this.activeLoaders === 0) {
                    this.loaderElement.style.display = 'none';
                }
            }, 300);
        }
    }

    /**
     * Fuerza el ocultamiento del loader sin importar cuántos estén activos
     */
    static forceHide() {
        this.init();
        this.activeLoaders = 0;

        if (!this.loaderElement) {
            return;
        }

        document.body.classList.remove('loader-active');
        this.loaderElement.classList.remove('fade-in');
        this.loaderElement.style.display = 'none';
    }

    /**
     * Wrapper para ejecutar una función asíncrona mostrando el loader
     * @param fn - Función asíncrona a ejecutar
     * @param text - Texto opcional para el loader
     */
    static async withLoader(fn, text = 'Cargando') {
        try {
            this.show(text);
            const result = await fn();
            return result;
        } finally {
            this.hide();
        }
    }

    /**
     * Obtiene el número de loaders activos
     */
    static getActiveCount() {
        return this.activeLoaders;
    }
}

export default LoaderHelpers;
