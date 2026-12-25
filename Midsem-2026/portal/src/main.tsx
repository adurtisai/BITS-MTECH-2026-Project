import React from 'react';
import {createRoot} from 'react-dom/client';
import {BrowserRouter} from 'react-router-dom';
import '@fontsource/inter/400.css';
import '@fontsource/inter/500.css';
import '@fontsource/inter/600.css';
import '@fontsource/inter/700.css';
import './original.css';
import './style.css';
import './readability.css';
import App from './App';
class Boundary extends React.Component<{children:React.ReactNode},{error:string}>{state={error:''};static getDerivedStateFromError(e:Error){return {error:e.message}}render(){return this.state.error?<div role="alert" className="astro-error">The page could not render: {this.state.error}<button onClick={()=>location.reload()}>Reload portal</button></div>:this.props.children}}
createRoot(document.getElementById('root')!).render(<Boundary><BrowserRouter><App/></BrowserRouter></Boundary>);
